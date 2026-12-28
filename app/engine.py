"""The app's engine: everything its screens ask for, as plain functions.

It does NOT re-implement any analysis. It starts the same tools the rest of the
program uses (tools/analyze_folder.py, tools/compare_plate.py, tools/preview_detection.py,
tools/viewer_data.py, tools/clumping.py), each in its own environment of the one-click
install, and it reads what they wrote. It keeps the same run files as the classic page
(<folder>/RESULTS/_gui_run.json and _gui_live_log.txt), so a run started in one shows
up in the other.

Runs in the `gui` environment: standard library + numpy + scipy + tifffile + openpyxl +
Pillow (all pinned by the installers).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
for _p in (REPO, REPO / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import detection_profiles  # noqa: E402

VIEWER_VERSION = 2          # tools/viewer_data.py; older files are made again

SENSORS = [
    {"key": "jgcamp8s", "name": "jGCaMP8s", "kind": "Genetic sensor, slower",
     "note": "Read with the CASCADE model for jGCaMP8s."},
    {"key": "jgcamp8f", "name": "jGCaMP8f", "kind": "Genetic sensor, fast",
     "note": "Read with the CASCADE model for jGCaMP8f. Needs movies filmed fast "
             "(15 frames per second or more)."},
    {"key": "fluo4", "name": "Fluo-4 AM", "kind": "Dye",
     "note": "Dyes have no firing model, so flashes are counted directly."},
]
SENSOR_KEYS = [s["key"] for s in SENSORS]
RUN_STATE = "_gui_run.json"
RUN_LOG = "_gui_live_log.txt"
GROUPS_FILE = "_app_groups.json"
WELL_RE = re.compile(r"^([A-H])([0-9]{2})(?:_s[0-9]+)?$")
GROUP_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]      # as in compare_plate.py
HEADLINE_GRAPHS = [("Percent_active", "How many cells fired"),
                   ("Average_firing_rate", "How often they fired"),
                   ("and_how_big_vs_chance", "How much they fired together (above chance)"),
                   ("Network_bursts", "How often the whole network fired at once")]
TILES = [("Cells tracked", "Cells"), ("Percent active", "Fired at least once"),
         ("Typical firing rate (median /min)", "Typical firings per minute"),
         ("Togetherness (STTC, -1 to +1)", "Togetherness"),
         ("Network bursts", "Network bursts")]
IS_MAC = sys.platform == "darwin"
MAP_LAYERS_MAX = 6
PLATE_FIELDS = [("filmed", "Filmed on"), ("batch", "Batch or differentiation"),
                ("age", "Days in culture"), ("notes", "Notes")]
PICTURE_TYPES = (".tif", ".tiff", ".png", ".jpg", ".jpeg")


class Problem(Exception):
    """Something the person can fix; the message is shown to them as it is."""


# ── The install ─────────────────────────────────────────────────────────────
def conda_base() -> Path:
    raw = os.environ.get("CNP_CONDA_BASE")
    if not raw or not (Path(raw) / "envs").is_dir():
        raise Problem("The program's own Python was not found. Open CaDence from its "
                      "app icon, or run the installer again.")
    return Path(raw)


def env_python(name: str) -> Path:
    base = conda_base()
    return base / "envs" / name / ("python.exe" if os.name == "nt" else "bin/python")


def install_dir() -> Path:
    return conda_base().parent


def tool_env() -> dict:
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1"}


def run_tool(argv: list, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=str(REPO), env=tool_env(),
                          timeout=timeout)


# ── What the app remembers between openings ─────────────────────────────────
_state_lock = threading.Lock()


def _state_path() -> Path:
    return install_dir() / "app_state.json"


def load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def update_state(**changes) -> dict:
    with _state_lock:
        s = load_state()
        s.update(changes)
        tmp = _state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
        tmp.replace(_state_path())
        return s


def remember_folder(folder: Path, **choices) -> None:
    s = load_state()
    recent = [f for f in s.get("recent", []) if f != str(folder)]
    per = s.get("folders", {})
    if choices:
        per[str(folder)] = {**per.get(str(folder), {}), **choices}
    keep = [str(folder), *recent][:12]
    update_state(recent=keep, folders={k: v for k, v in per.items() if k in keep})


def known_folders() -> list[Path]:
    return [Path(f) for f in load_state().get("recent", [])]


# ── Folders ─────────────────────────────────────────────────────────────────
def clean_path(raw: str) -> Path:
    raw = (raw or "").strip().strip('"').strip("'")
    if not raw:
        raise Problem("No folder was chosen.")
    return Path(os.path.expanduser(raw)).resolve()


def example_folder() -> Path:
    return install_dir() / "example plate"


def is_tif(p: Path) -> bool:
    return p.is_file() and p.suffix.lower() in (".tif", ".tiff") and not p.name.startswith("._")


def movie_files(folder: Path) -> list[Path]:
    """One .tif per movie (the first part of movies the microscope split in two)."""
    return sorted(p for p in folder.iterdir()
                  if is_tif(p) and not re.search(r"-file\d+$", p.stem, re.IGNORECASE))


def plate_books(folder: Path) -> dict:
    """{recording: workbook} of an analysed folder; the same rule as compare_plate.py."""
    books = {}
    for wb in sorted(folder.glob("*/suite2p/plane0/*_metrics.xlsx")):
        rid = wb.parent.parent.parent.name
        if wb.name in (f"{folder.name}_{rid}_metrics.xlsx", f"{rid}_metrics.xlsx"):
            books[rid] = wb
    return books


def guess_sensor(folder: Path) -> str | None:
    s = str(folder).lower()
    if "fluo" in s:
        return "fluo4"
    if any(k in s for k in ("srs10", "jgcamp8f", "gc8f")):
        return "jgcamp8f"
    if any(k in s for k in ("srs9", "jgcamp8s", "gc8s")):
        return "jgcamp8s"
    return None


def folder_hint(folder: Path) -> str:
    """Name a folder one step in that does hold movies, when there is one."""
    try:
        subs = [d for d in sorted(folder.iterdir()) if d.is_dir() and not d.name.startswith(".")][:200]
        for d in subs:
            if any(is_tif(p) for p in d.iterdir()):
                return f' The movies seem to be one folder further in, for example in "{d.name}".'
    except OSError:
        pass
    return ""


def folder_info(raw: str) -> dict:
    folder = clean_path(raw)
    if not folder.is_dir():
        raise Problem(f"That folder does not exist any more: {folder}")
    if folder.name == "RESULTS" and any(folder.glob("*_metrics.xlsx")):
        raise Problem("That is the RESULTS folder. Pick the folder it is in.")
    movies = movie_files(folder)
    done = sorted(p.parent.parent.parent.name for p in folder.glob("*/suite2p/plane0/F.npy"))
    books = plate_books(folder)
    if not movies and not done:
        raise Problem("There are no .tif movies directly inside this folder. Pick the folder "
                      "that holds the movies themselves, not a folder above it."
                      + folder_hint(folder))
    remember_folder(folder)
    per = dict(load_state().get("folders", {}).get(str(folder), {}))
    last = read_run(folder) or {}
    argv = [str(a) for a in last.get("argv") or []]     # a run started from the classic page
    for key, flag in (("sensor", "--indicator"), ("profile", "--profile")):
        if not per.get(key):
            per[key] = last.get(key) or (argv[argv.index(flag) + 1] if flag in argv[:-1] else None)
    if per.get("profile") not in [p["name"] for p in detection_profiles.load_all()]:
        per["profile"] = None
    if per.get("sensor") not in SENSOR_KEYS:
        per["sensor"] = None
    example = folder == example_folder().resolve()
    return {"path": str(folder), "name": folder.name, "movies": len(movies),
            "found_cells": len(done), "analyzed": len(books), "example": example,
            "sensor": per.get("sensor") or ("jgcamp8s" if example else guess_sensor(folder)),
            "profile": per.get("profile") or detection_profiles.DEFAULT_NAME,
            "run": run_status(folder, brief=True)}


def make_example() -> dict:
    from make_example_movies import make_example as make
    return folder_info(str(make(example_folder())))


def home() -> dict:
    s = load_state()
    recent = []
    for f in s.get("recent", []):
        p = Path(f)
        if p.is_dir():
            recent.append({"path": f, "name": p.name, "where": str(p.parent),
                           "analyzed": len(plate_books(p)),
                           "running": run_alive(read_run(p))})
    return {"recent": recent, "running": [r["path"] for r in recent if r["running"]],
            "queue": queue_info(), "sensors": SENSORS, "profiles": profiles(),
            "default_profile": detection_profiles.DEFAULT_NAME,
            "platform": "mac" if IS_MAC else ("windows" if os.name == "nt" else "linux"),
            "install": str(install_dir()), "version": version(),
            "clump_limit": s.get("clump_limit")}


def version() -> str:
    try:
        return (REPO / "app" / "VERSION").read_text().strip()
    except Exception:
        return "dev"


# ── Checking a folder (changes nothing) ─────────────────────────────────────
CHECK_ROW = re.compile(r"^  (\S+)\s+(\d+) frames\s+(?:([\d.]+)s|\?)\s+"
                       r"(?:([\d.]+) Hz \(.*?\)|NO RATE\b.*?--fps)\s+"
                       r"(SKIP \(done\)|REDO \(.*?\)|run)")


def parse_check(text: str) -> list[dict]:
    out = []
    for ln in text.splitlines():
        m = CHECK_ROW.match(ln)
        if m:
            todo = "skip" if m[5].startswith("SKIP") else "redo" if m[5].startswith("REDO") else "run"
            out.append({"id": m[1], "frames": int(m[2]), "sec": float(m[3]) if m[3] else None,
                        "fps": float(m[4]) if m[4] else None, "todo": todo})
    return out


def analyze_argv(folder: Path, sensor: str, profile: str, *, dry_run=False, force=False,
                 delete_bin=False, fps=None) -> list[str]:
    if sensor not in SENSOR_KEYS:
        raise Problem("Choose which calcium sensor was used.")
    argv = [str(env_python("analysis")), str(REPO / "tools" / "analyze_folder.py"), str(folder),
            "--indicator", sensor, "--profile", profile]
    if dry_run:
        argv.append("--dry-run")
    if force:
        argv.append("--force")
    if delete_bin:
        argv.append("--delete-bin")
    if fps:
        argv += ["--fps", str(float(fps))]
    return argv


def minutes_text(minutes: float) -> str:
    if minutes < 55:
        return f"about {max(5, round(minutes / 5) * 5)} minutes"
    hours = minutes / 60
    return f"about {hours:.0f} hour{'s' if round(hours) != 1 else ''}"


def check(raw: str, sensor: str, profile: str, force=False, fps=None) -> dict:
    folder = clean_path(raw)
    r = run_tool(analyze_argv(folder, sensor, profile, dry_run=True, force=force, fps=fps))
    out = r.stdout + r.stderr
    rows = parse_check(out)
    todo = [x for x in rows if x["todo"] != "skip"]
    res = {"ok": r.returncode == 0, "rows": rows, "todo": len(todo), "details": out[-6000:],
           "problem": None, "warnings": [], "time": None,
           "key": json.dumps([str(folder), sensor, profile, bool(force), fps])}
    if r.returncode != 0:
        res["problem"] = ("These files do not say how fast they were filmed. Open \"More "
                          "options\", type the frames per second, and the check runs again."
                          if "NO RATE" in out else
                          "The check found a problem with this folder. The details are below.")
        return res
    if todo and sum(x["frames"] for x in todo) / len(todo) >= 1000:
        per_1800 = 5.5 if IS_MAC else 45.0          # one 3-minute, 1024 x 1024 movie
        res["time"] = minutes_text(sum(x["frames"] for x in todo) / 1800 * per_1800)
    if any(x["todo"] == "redo" for x in rows):
        res["warnings"].append("Some movies were analyzed before with different cell settings. "
                               "They will be analyzed again and their earlier results replaced.")
    slow = [x["id"] for x in rows if x["fps"] and x["fps"] < 15]
    if sensor == "jgcamp8f" and slow:
        res["warnings"].append(
            f"jGCaMP8f is a fast sensor, but {len(slow)} of these movies have fewer than 15 "
            "frames per second. Its firing model misses most activity at that speed. Choose "
            "Fluo-4 instead: that counts flashes directly and does not use the model.")
    return res


# ── Running an analysis in the background ───────────────────────────────────
def read_run(folder: Path) -> dict | None:
    try:
        return json.loads((folder / "RESULTS" / RUN_STATE).read_text())
    except Exception:
        return None


def run_alive(state: dict | None) -> bool:
    """Is the analysis recorded in `state` still running, and really ours?"""
    if not state or not state.get("pid"):
        return False
    pid = int(state["pid"])
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            k32.GetExitCodeProcess(h, ctypes.byref(code))
            if code.value != 259:
                return False
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
            created = ((c.dwHighDateTime << 32) + c.dwLowDateTime) / 1e7 - 11644473600
            return abs(created - float(state.get("t0", 0))) < 60
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:        # a finished child of this program lingers until it is collected
        if os.waitpid(pid, os.WNOHANG)[0] != 0:
            return False
    except ChildProcessError:
        pass
    r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
    return "analyze_folder.py" in r.stdout


def start(raw: str, sensor: str, profile: str, force=False, delete_bin=True, fps=None) -> dict:
    folder = clean_path(raw)
    if run_alive(read_run(folder)):
        raise Problem("This folder is already being analyzed.")
    argv = analyze_argv(folder, sensor, profile, force=force, delete_bin=delete_bin, fps=fps)
    results = folder / "RESULTS"
    results.mkdir(exist_ok=True)
    kw = {"creationflags": 0x00000200 | 0x08000000} if os.name == "nt" else {"start_new_session": True}
    with open(results / RUN_LOG, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, cwd=str(REPO), env=tool_env(), **kw)
    (results / RUN_STATE).write_text(json.dumps(
        {"pid": proc.pid, "argv": argv, "t0": time.time(),
         "started": time.strftime("%Y-%m-%d %H:%M"), "sensor": sensor, "profile": profile}))
    remember_folder(folder, sensor=sensor, profile=profile)
    if IS_MAC:          # keep the Mac from going to sleep while this run lasts (a closed lid still sleeps)
        try:
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(proc.pid)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception:
            pass
    return run_status(folder)


# ── Waiting list: folders to analyze one after another ──────────────────────
def _queue_path() -> Path:
    return install_dir() / "app_queue.json"


def load_queue() -> dict:
    try:
        q = json.loads(_queue_path().read_text(encoding="utf-8"))
        return {"runner": q.get("runner"), "items": list(q.get("items") or [])}
    except Exception:
        return {"runner": None, "items": []}


def save_queue(q: dict) -> None:
    tmp = _queue_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(q, indent=1), encoding="utf-8")
    tmp.replace(_queue_path())


def _runner_alive(pid) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True)
        return "python" in r.stdout.lower()
    r = subprocess.run(["ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True)
    return "queue_runner.py" in r.stdout


def queue_info() -> list[dict]:
    return [{"path": i["folder"], "name": Path(i["folder"]).name, "sensor": i.get("sensor"),
             "profile": i.get("profile")} for i in load_queue()["items"]]


def queue_add(raw: str, sensor: str, profile: str, force=False, delete_bin=True, fps=None) -> list[dict]:
    """Analyze this folder when the analysis that is running now has finished."""
    folder = clean_path(raw)
    if run_alive(read_run(folder)):
        raise Problem("This folder is already being analyzed.")
    if sensor not in SENSOR_KEYS:
        raise Problem("Choose the sensor first.")
    with _state_lock:
        q = load_queue()
        q["items"] = [i for i in q["items"] if i["folder"] != str(folder)]
        q["items"].append({"folder": str(folder), "sensor": sensor, "profile": profile,
                           "force": bool(force), "delete_bin": bool(delete_bin), "fps": fps})
        if not _runner_alive(q.get("runner")):
            kw = {"creationflags": 0x00000200 | 0x08000000} if os.name == "nt" else {"start_new_session": True}
            proc = subprocess.Popen([sys.executable, str(REPO / "app" / "queue_runner.py")],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, cwd=str(REPO), env=tool_env(), **kw)
            q["runner"] = proc.pid
        save_queue(q)
    remember_folder(folder, sensor=sensor, profile=profile)
    return queue_info()


def queue_remove(raw: str) -> list[dict]:
    folder = str(clean_path(raw))
    with _state_lock:
        q = load_queue()
        q["items"] = [i for i in q["items"] if i["folder"] != folder]
        save_queue(q)
    return queue_info()


def queue_next() -> dict | None:
    """Take the next folder off the list (used by app/queue_runner.py)."""
    with _state_lock:
        q = load_queue()
        if not q["items"]:
            return None
        item = q["items"].pop(0)
        save_queue(q)
        return item


def stop(raw: str) -> dict:
    folder = clean_path(raw)
    state = read_run(folder)
    if run_alive(state):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(state["pid"]), "/T", "/F"], capture_output=True)
            else:
                os.killpg(int(state["pid"]), signal.SIGTERM)
        except Exception:
            pass
        state["stopped"] = time.strftime("%Y-%m-%d %H:%M")
        (folder / "RESULTS" / RUN_STATE).write_text(json.dumps(state))
        for _ in range(30):
            if not run_alive(state):
                break
            time.sleep(0.1)
    return run_status(folder)


def read_log(folder: Path) -> str:
    try:
        with open(folder / "RESULTS" / RUN_LOG, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except FileNotFoundError:
        return ""
    # TensorFlow's progress bars rewrite one line many times; keep only the last copy.
    return "\n".join(ln.split("\r")[-1] for ln in text.splitlines())


S1_HEAD = re.compile(r"^\[(\d+)/(\d+)\] (\S+)", re.M)
S23_HEAD = re.compile(r"^# STAGES 2-3 \[(\d+)/(\d+)\] (\S+)", re.M)
S1_SUMMARY = re.compile(r"^  (\S+)\s+(ok|FAILED)\s+(.*?)\s+\d+s", re.M)
FINAL_ROW = re.compile(r"^  (\S+)\s+(ok(?: \(already done\))?|FAILED.*?|SKIPPED.*?)\s+\d+s\s*$", re.M)


def movie_steps(log: str, alive: bool) -> list[dict]:
    """Where each movie is, from the run's own headings."""
    rows = {r["id"]: {"id": r["id"], "state": "done1" if r["todo"] == "skip" else "waiting",
                      "note": ""} for r in parse_check(log)}

    def row(rid):
        return rows.setdefault(rid, {"id": rid, "state": "waiting", "note": ""})

    s23_at = log.find("# STAGES 2-3")
    stage1 = log if s23_at < 0 else log[:s23_at]
    heads = S1_HEAD.findall(stage1)
    for k, (_i, _n, rid) in enumerate(heads):
        row(rid)["state"] = "cells" if (k == len(heads) - 1 and s23_at < 0 and alive) else "done1"
    summary_at = stage1.find("\nSUMMARY")
    if summary_at >= 0:
        for rid, status, detail in S1_SUMMARY.findall(stage1[summary_at:]):
            if status == "ok":
                row(rid)["state"] = "done1"
            else:
                row(rid).update(state="failed", note="Finding the cells failed: " + detail.strip())
    if s23_at >= 0:
        heads = S23_HEAD.findall(log)
        for k, (_i, _n, rid) in enumerate(heads):
            last = k == len(heads) - 1
            row(rid)["state"] = "measuring" if (last and alive) else "done"
        final_at = log.rfind("\nSUMMARY")
        if final_at > s23_at:
            for rid, status in FINAL_ROW.findall(log[final_at:]):
                if status.startswith("ok"):
                    row(rid)["state"] = "done"
                else:
                    row(rid).update(state="failed", note=status.split(":", 1)[-1].strip()
                                    if ":" in status else "The analysis of this movie failed.")
        elif not alive and heads:
            row(heads[-1][2])["state"] = "stopped"
    if not alive:
        for r in rows.values():
            if r["state"] in ("cells", "measuring"):
                r["state"] = "stopped"
    return list(rows.values())


def run_progress(log: str) -> tuple[float, str]:
    s2 = S23_HEAD.findall(log)
    if s2:
        i, n, rid = s2[-1]
        return 0.8 + 0.2 * (int(i) - 1) / int(n), f"Measuring activity: {rid} ({i} of {n})"
    s1 = S1_HEAD.findall(log)
    if s1:
        i, n, rid = s1[-1]
        return 0.8 * (int(i) - 1) / int(n), f"Finding the cells: {rid} ({i} of {n})"
    return 0.0, "Getting ready"


def run_status(folder: Path | str, brief=False) -> dict:
    folder = clean_path(str(folder))
    state = read_run(folder)
    if not state:
        return {"state": "none"}
    alive = run_alive(state)
    out = {"state": "running" if alive else "ended", "started": state.get("started"),
           "sensor": state.get("sensor"), "profile": state.get("profile")}
    if brief and not alive:
        return out
    log = read_log(folder)
    if alive:
        frac, words = run_progress(log)
        elapsed = time.time() - float(state.get("t0", time.time()))
        out.update(fraction=frac, words=words, elapsed=elapsed,
                   left=(elapsed * (1 - frac) / frac) if frac >= 0.08 and elapsed > 60 else None)
    else:
        m = re.search(r"(\d+)/(\d+) recordings analysed", log)
        if m:
            out.update(outcome="all" if m[1] == m[2] else "some", ok=int(m[1]), total=int(m[2]))
        else:
            out.update(outcome="stopped" if state.get("stopped") else "broke")
    if not brief:
        out["movies"] = movie_steps(log, alive)
        out["details"] = "\n".join(log.splitlines()[-60:])
    return out


def active_runs() -> list[dict]:
    return [{"path": str(f), "name": f.name} for f in known_folders()
            if f.is_dir() and run_alive(read_run(f))]


# ── Results: recordings, pictures, outlines, traces ─────────────────────────
_cache: dict = {}
_cache_lock = threading.Lock()


def cached(key, stamp, make):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
    value = make()
    with _cache_lock:
        if len(_cache) > 400:
            _cache.clear()
        _cache[key] = (stamp, value)
    return value


def mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def read_sheet(xlsx: Path, name: str) -> list[tuple]:
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        return [tuple(r) for r in wb[name].iter_rows(values_only=True)] if name in wb.sheetnames else []
    finally:
        wb.close()


def key_numbers(xlsx: Path) -> list[dict]:
    def make():
        rows = []
        for r in read_sheet(xlsx, "Key Numbers")[1:]:
            if not r or r[0] is None:
                continue
            label = str(r[0])
            if label.startswith("- ") and label.endswith(" -"):
                rows.append({"heading": label.strip("- ").capitalize()})
            else:
                rows.append({"measure": label, "value": "" if r[1] is None else str(r[1]),
                             "meaning": str(r[2] or "") if len(r) > 2 else ""})
        return rows
    return cached(("key", str(xlsx)), mtime(xlsx), make)


def recordings(raw: str) -> dict:
    folder = clean_path(raw)
    books = plate_books(folder)
    out = []
    for plane0 in sorted(folder.glob("*/suite2p/plane0")):
        if not (plane0 / "F.npy").is_file():
            continue
        rid = plane0.parent.parent.name
        rec = {"id": rid, "analyzed": rid in books, "tiles": []}
        m = WELL_RE.match(rid)
        rec["well"] = m[1] + m[2] if m else None
        if rid in books:
            try:
                nums = {r["measure"]: r["value"] for r in key_numbers(books[rid]) if "measure" in r}
                rec["tiles"] = [{"label": short, "value": nums.get(full, "")} for full, short in TILES]
                rec["minutes"] = nums.get("Recording length (min)", "")
                rec["warnings"] = list_warnings(plane0, nums, pretend=folder == example_folder().resolve())
            except Exception as exc:        # e.g. the workbook is open in Excel on Windows
                rec["analyzed"] = False
                rec["note"] = f"Its workbook could not be read ({exc})."
        out.append(rec)
    return {"folder": str(folder), "recordings": out}


def _num(v):
    try:
        return float(str(v).replace("%", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


MIN_ACTIVE = 5      # as in tools/compare_plate.py --min-active


def list_warnings(plane0: Path, nums: dict, pretend=False) -> list[str]:
    """Plain-word cautions about one recording, from what its results already say.

    Each one states a fact of this recording; none changes a number."""
    out = []
    n_cells, n_fired = _num(nums.get("Cells tracked")), _num(nums.get("Cells that fired (active)"))
    minutes = _num(nums.get("Recording length (min)"))
    if n_cells == 0:
        out.append("No cells were found in this movie. If you can see cells in the picture, "
                   "the cell size in the cell setting may not fit.")
    elif n_fired == 0:
        out.append("No cell fired in this movie, so togetherness and network bursts cannot be "
                   "judged. Comparisons leave those numbers of this movie out.")
    elif n_fired is not None and n_fired < MIN_ACTIVE:
        out.append(f"Only {int(n_fired)} {'cell' if n_fired == 1 else 'cells'} fired. That is too few to "
                   f"judge togetherness or network bursts (at least {MIN_ACTIVE} are needed), so "
                   "comparisons leave those numbers of this movie out.")
    if minutes is not None and 0 < minutes < 1.5 and not pretend:   # the example movies are short on purpose
        out.append(f"This movie is short ({minutes * 60:.0f} seconds). Togetherness and bursts "
                   "from a short movie are rough: a few minutes is better.")
    try:
        trim = json.loads((plane0 / "frame_trim.json").read_text())
        if int(trim.get("n_trimmed") or 0) > 0:
            n = int(trim["n_trimmed"])
            out.append(f"The last {n} frame{'s' if n > 1 else ''} of this movie {'were' if n > 1 else 'was'} "
                       "dark and left out.")
    except Exception:
        pass
    try:
        rule = json.loads((plane0 / "cell_rule.json").read_text())
        if "TIF" not in str((rule.get("calibration") or {}).get("source", "TIF")):
            out.append("This file does not record its pixel size, so the one from the cell "
                       "setting was used to decide which outlines are big enough to be cells.")
    except Exception:
        pass
    return out


def start_excess(times, seconds: float) -> str | None:
    """A caution when the first 30 s hold far more firings than the rest of the movie."""
    import numpy as np
    if seconds < 90 or not len(times):
        return None
    t = np.asarray(times, float)
    early, late = (t < 30).sum() / 30.0, (t >= 30).sum() / (seconds - 30.0)
    if early >= 2 * late and (t < 30).sum() >= 20:
        ratio = early / late if late > 0 else float("inf")
        much = f"{ratio:.1f} times" if ratio < 50 else "many times"
        return (f"The cells fire {much} more in the first 30 seconds than in the rest of the "
                "movie. That can be real, but it is also what a picture that fades quickly at "
                "the start looks like (bleaching). Look at the traces: if they all slope down "
                "at the start, do not trust a burst at 0 seconds.")
    return None


def plane0_of(raw: str, rid: str) -> Path:
    folder = clean_path(raw)
    if not re.fullmatch(r"[^/\\]+", rid or "") or rid in (".", ".."):
        raise Problem("Unknown recording.")
    plane0 = folder / rid / "suite2p" / "plane0"
    if not (plane0 / "F.npy").is_file():
        raise Problem(f"The recording {rid} has not been analyzed yet.")
    return plane0


def picture(raw: str, rid: str, kind: str = "mean") -> bytes:
    """The recording's average (or brightest-moments) image as a PNG."""
    plane0 = plane0_of(raw, rid)

    def make():
        import numpy as np
        from PIL import Image
        ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
        ly, lx = int(ops["Ly"]), int(ops["Lx"])
        img = np.asarray(ops["meanImg"], np.float64)
        if kind == "max" and ops.get("max_proj") is not None:
            mp = np.asarray(ops["max_proj"], np.float64)
            y0 = int(ops.get("yrange", [0, ly])[0])
            x0 = int(ops.get("xrange", [0, lx])[0])
            img = np.full((ly, lx), float(np.percentile(mp, 1)))
            img[y0:y0 + mp.shape[0], x0:x0 + mp.shape[1]] = mp[:ly - y0, :lx - x0]
        lo, hi = np.percentile(img, [1, 99.8])
        g = np.clip((img - lo) / max(hi - lo, 1e-9), 0, 1) ** 0.8
        buf = io.BytesIO()
        Image.fromarray((g * 255).astype(np.uint8), "L").save(buf, "PNG")
        return buf.getvalue()
    return cached(("pic", str(plane0), kind), mtime(plane0 / "ops.npy"), make)


def outline_edges(ypix, xpix) -> list[int]:
    """The outline of one cell as pixel-edge segments [x1, y1, x2, y2, ...]."""
    import numpy as np
    y0, x0 = int(ypix.min()), int(xpix.min())
    m = np.zeros((int(ypix.max()) - y0 + 3, int(xpix.max()) - x0 + 3), bool)
    m[ypix - y0 + 1, xpix - x0 + 1] = True
    segs = []
    # A horizontal edge sits between two rows where one is inside and one outside.
    hy, hx = np.nonzero(m[1:, :] != m[:-1, :])
    vy, vx = np.nonzero(m[:, 1:] != m[:, :-1])
    oy, ox = y0 - 1, x0 - 1
    order = np.lexsort((hx, hy))
    hy, hx = hy[order], hx[order]
    k = 0
    while k < len(hy):                         # join edges that continue each other
        j = k
        while j + 1 < len(hy) and hy[j + 1] == hy[k] and hx[j + 1] == hx[j] + 1:
            j += 1
        segs += [int(hx[k] + ox), int(hy[k] + 1 + oy), int(hx[j] + 1 + ox), int(hy[k] + 1 + oy)]
        k = j + 1
    order = np.lexsort((vy, vx))
    vy, vx = vy[order], vx[order]
    k = 0
    while k < len(vx):
        j = k
        while j + 1 < len(vx) and vx[j + 1] == vx[k] and vy[j + 1] == vy[j] + 1:
            j += 1
        segs += [int(vx[k] + 1 + ox), int(vy[k] + oy), int(vx[k] + 1 + ox), int(vy[j] + 1 + oy)]
        k = j + 1
    return segs


def workbook_of(plane0: Path) -> Path | None:
    rid, plate = plane0.parent.parent.name, plane0.parent.parent.parent.name
    for name in (f"{rid}_metrics.xlsx", f"{plate}_{rid}_metrics.xlsx"):
        if (plane0 / name).is_file():
            return plane0 / name
    return None


def table(rows: list[tuple]) -> list[dict]:
    if not rows:
        return []
    head = [str(h) for h in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:] if r and r[0] is not None]


def cells(raw: str, rid: str) -> dict:
    """Every outline of the recording: where it is, whether it counts as a cell, how it fired."""
    plane0 = plane0_of(raw, rid)
    xlsx = workbook_of(plane0)

    def make():
        import numpy as np
        stat = np.load(plane0 / "stat.npy", allow_pickle=True)
        iscell = np.load(plane0 / "iscell.npy", allow_pickle=True)[:, 0].astype(bool)
        ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
        per, sync, bursts = {}, {}, []
        if xlsx:
            per = {int(r["original_suite2p_roi_index"]): r for r in table(read_sheet(xlsx, "Per_Cell"))}
            sync = {int(r["original_suite2p_roi_index"]): r for r in table(read_sheet(xlsx, "Synchrony"))}
            bursts = [{"on": float(r["onset_sec"]), "off": float(r["offset_sec"])}
                      for r in table(read_sheet(xlsx, "Network_Bursts"))
                      if r.get("onset_sec") is not None and r.get("offset_sec") is not None]
        um = None
        try:
            um = float(json.loads((plane0 / "cell_rule.json").read_text())["um_per_px"])
        except Exception:
            pass
        out = []
        for i, s in enumerate(stat):
            ypix, xpix = np.asarray(s["ypix"]), np.asarray(s["xpix"])
            if ypix.size == 0:
                continue
            p, sy = per.get(i, {}), sync.get(i, {})
            n = p.get("n_events")
            st = sy.get("mean_STTC_gated")
            out.append({
                "roi": i, "cell": bool(iscell[i]),
                "x": round(float(xpix.mean()) + 0.5, 1), "y": round(float(ypix.mean()) + 0.5, 1),
                "across_um": round(2 * (ypix.size / np.pi) ** 0.5 * um, 1) if um else None,
                "edges": outline_edges(ypix, xpix),
                "firings": int(n) if n is not None else None,
                "per_min": round(float(p["event_rate_per_min"]), 1)
                if p.get("event_rate_per_min") is not None else None,
                "together": round(float(st), 2) if isinstance(st, (int, float)) and st == st else None,
            })
        fps = float(ops["fs"])
        return {"id": rid, "width": int(ops["Lx"]), "height": int(ops["Ly"]), "um_per_px": um,
                "seconds": round(int(ops["nframes"]) / fps, 2), "fps": round(fps, 3),
                "cells": out, "bursts": bursts, "analyzed": xlsx is not None,
                "key_numbers": key_numbers(xlsx) if xlsx else [],
                "workbook": str(xlsx) if xlsx else None}
    stamp = (mtime(plane0 / "iscell.npy"), mtime(xlsx) if xlsx else 0, mtime(plane0 / "stat.npy"))
    return cached(("cells", str(plane0)), stamp, make)


_viewer_locks: dict = {}


def viewer_data(plane0: Path):
    """The recording's traces and firing times (made once per recording, then kept)."""
    import numpy as np
    out = plane0 / "viewer_data.npz"
    xlsx = workbook_of(plane0)
    newest = max(mtime(xlsx) if xlsx else 0, mtime(plane0 / "iscell.npy"),
                 mtime(plane0 / "cascade_spike_prob.npy"))
    with _cache_lock:
        lock = _viewer_locks.setdefault(str(plane0), threading.Lock())
    with lock:
        fresh = mtime(out) >= newest
        if fresh:
            try:
                with np.load(out, allow_pickle=False) as d:
                    fresh = int(d["version"]) >= VIEWER_VERSION
            except Exception:
                fresh = False
        if not fresh:
            r = run_tool([env_python("analysis"), REPO / "tools" / "viewer_data.py", plane0],
                         timeout=1800)
            if r.returncode != 0 or not out.is_file():
                raise Problem("The traces of this recording could not be prepared.\n"
                              + (r.stdout + r.stderr)[-800:])

        def make():
            with np.load(out, allow_pickle=False) as d:
                return {k: d[k] for k in d.files}
        return cached(("viewer", str(plane0)), mtime(out), make)


def firings(raw: str, rid: str) -> dict:
    """When every cell fired (for the picture of all cells at once)."""
    import numpy as np
    d = viewer_data(plane0_of(raw, rid))
    off, times = d["event_offsets"], np.round(d["event_times"], 2)
    return {"cells": [{"roi": int(r), "times": times[off[i]:off[i + 1]].tolist()}
                      for i, r in enumerate(d["roi"])],
            "seconds": round(d["dff"].shape[1] / float(d["fps"]), 2),
            "source": str(d["source"]), "exact": bool(d["counts_match"]),
            "mismatch": str(d["mismatch"]),
            "warnings": [w for w in [start_excess(d["event_times"], d["dff"].shape[1] / float(d["fps"]))] if w]}


def pairs(raw: str, rid: str) -> dict:
    """Pairs of cells and how much they fire together (the analysis's own pairwise score)."""
    import numpy as np
    d = viewer_data(plane0_of(raw, rid))
    a, b, sc = d["pair_a"], d["pair_b"], d["pair_score"]
    keep = np.where(sc >= 0.2)[0]                 # weaker pairs are never drawn
    keep = keep[np.argsort(-sc[keep])][:8000]
    return {"pairs": [[int(a[i]), int(b[i]), round(float(sc[i]), 2)] for i in keep],
            "counted": int(len(sc)), "exact": bool(d["pairs_match"])}


# ── Playing the movie ───────────────────────────────────────────────────────
def movie_prepare(raw: str, rid: str) -> dict:
    """Make the small copy of the movie if needed; says "making" (with progress) or "ready"."""
    import movie
    st = movie.prepare(plane0_of(raw, rid))
    if st["state"] == "failed":
        raise Problem(st["problem"])
    return st


def movie_bytes(raw: str, rid: str) -> bytes:
    import movie
    plane0 = plane0_of(raw, rid)
    if not movie.ready(plane0):
        raise Problem("The movie is not prepared yet.")
    return movie.movie_file(plane0).read_bytes()


def trace(raw: str, rid: str, roi: int) -> dict:
    import numpy as np
    d = viewer_data(plane0_of(raw, rid))
    where = np.nonzero(d["roi"] == int(roi))[0]
    if not where.size:
        raise Problem("That outline is not counted as a cell, so it has no trace.")
    i = int(where[0])
    off = d["event_offsets"]
    return {"roi": int(roi), "fps": float(d["fps"]),
            "dff": np.round(d["dff"][i].astype(float), 4).tolist(),
            "times": np.round(d["event_times"][off[i]:off[i + 1]], 3).tolist()}


# ── How clumped the cells are ───────────────────────────────────────────────
_clump_locks: dict = {}


def clump_dir(folder: Path) -> Path:
    return folder / "RESULTS" / "clumping"


def _clump_read(folder: Path) -> dict | None:
    try:
        return json.loads((clump_dir(folder) / "clumping.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def _clump_fresh(folder: Path, data: dict | None) -> bool:
    """Was this folder measured with today's method, and has no recording changed since?"""
    import clumping as tool
    if not data or data.get("version") != tool.VERSION or data.get("settings") != tool.SETTINGS:
        return False
    now = {rid: tool.stamp_of(p0) for rid, p0 in tool.recordings_of(folder)}
    return now == {rid: r.get("stamp") for rid, r in (data.get("recordings") or {}).items()}


def clump_view(folder: Path, data: dict | None) -> dict:
    """What the screens need of a folder's clumping numbers."""
    import clumping as tool
    head, crowd = tool.MEASURES[0], tool.MEASURES[2]
    d, recs, units = clump_dir(folder), {}, {}
    for rid, r in ((data or {}).get("recordings") or {}).items():
        v = r.get("values") or {}
        recs[rid] = {"clumped": v.get(head), "covered": v.get(crowd), "clumps": r.get("n_clumps"),
                     "per_mm2": v.get(tool.MEASURES[3]), "size": v.get(tool.MEASURES[4]),
                     "cells_in": v.get(tool.MEASURES[5]), "used": bool(r.get("used")),
                     "why": r.get("why") or "", "um_per_px": r.get("um_per_px"),
                     "mask": str(d / "masks" / f"{rid}.png") if v else None,
                     "overlay": str(d / "overlays" / f"{rid}.png") if v else None}
    for unit, u in ((data or {}).get("units") or {}).items():
        units[unit] = {"clumped": u["values"].get(head), "covered": u["values"].get(crowd),
                       "fields": u.get("fields")}
    return {"recordings": recs, "units": units, "made": (data or {}).get("made"), "folder": str(d),
            "sheet": str(d / "all_recordings.png") if (d / "all_recordings.png").is_file() else None}


def clumping(raw: str) -> dict:
    """How clumped the cells of every recording are (measured once, then kept in RESULTS/clumping)."""
    import clumping as tool
    folder = clean_path(raw)
    if not tool.recordings_of(folder):
        return clump_view(folder, None)
    with _cache_lock:
        lock = _clump_locks.setdefault(str(folder), threading.Lock())
    with lock:
        data = _clump_read(folder)
        if not _clump_fresh(folder, data):
            r = run_tool([env_python("analysis"), REPO / "tools" / "clumping.py", folder], timeout=3600)
            data = _clump_read(folder)
            if r.returncode != 0 or data is None:
                raise Problem("How clumped the cells are could not be measured.\n"
                              + (r.stdout + r.stderr)[-800:])
    return clump_view(folder, data)


# ── The plate map: what is in each well ─────────────────────────────────────
def tidy_name(name) -> str:
    return " ".join(str(name or "").replace("=", " ").replace(",", " ").replace("|", " ").split())


def tidy_groups(groups: dict) -> dict:
    """{name: [units]} with tidy names; 'wt' and 'WT ' are one group; empty ones dropped."""
    out, seen = {}, {}
    for name, units in (groups or {}).items():
        name = tidy_name(name)
        units = [str(u) for u in units or []]
        if name and units:
            out.setdefault(seen.setdefault(name.casefold(), name), []).extend(units)
    return out


def tidy_layers(layers) -> list[dict]:
    """The plate map as a list of labels ("Genotype", "Coating", ...), each with its groups.

    A well is in at most one group of a label; names are tidy and no two labels share one."""
    out, seen = [], set()
    for lay in list(layers or [])[:MAP_LAYERS_MAX]:
        lay = lay if isinstance(lay, dict) else {}
        name = tidy_name(lay.get("name"))[:40] or f"Label {len(out) + 1}"
        while name.casefold() in seen:
            name += " (2)"
        seen.add(name.casefold())
        groups, taken = tidy_groups(lay.get("groups")), set()
        for g in list(groups):
            groups[g] = [u for u in dict.fromkeys(groups[g]) if u not in taken]
            taken.update(groups[g])
        out.append({"name": name, "groups": {g: us for g, us in groups.items() if us}})
    return out


def tidy_plate(plate) -> dict:
    plate = plate if isinstance(plate, dict) else {}
    return {k: " ".join(str(plate.get(k) or "").split())[:300] for k, _ in PLATE_FIELDS}


def compare_key(by: str, only: dict | None) -> str:
    return by if not only else f"{by} | {only['layer']} = {only['value']}"


def load_map(folder: Path, kind: str) -> dict:
    """The saved plate map of a folder (also one saved before maps had several labels)."""
    try:
        saved = json.loads((folder / "RESULTS" / GROUPS_FILE).read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    if saved.get("kind") != kind:
        saved = {}
    layers, results = saved.get("layers"), dict(saved.get("results") or {})
    if layers is None:
        layers = [{"name": "Group", "groups": saved["groups"]}] if saved.get("groups") else []
        if saved.get("result"):
            results[compare_key("Group", None)] = saved["result"]
    return {"layers": tidy_layers(layers), "plate": tidy_plate(saved.get("plate")),
            "by": saved.get("by"), "only": saved.get("only"), "results": results}


def write_map(folder: Path, kind: str, m: dict) -> None:
    names = {lay["name"] for lay in m["layers"]}
    m["results"] = {k: r for k, r in m["results"].items() if r.get("by", "Group") in names}
    first = m["layers"][0] if m["layers"] else None
    data = {"kind": kind, "layers": m["layers"], "plate": m["plate"], "by": m.get("by"),
            "only": m.get("only"), "results": m["results"],
            # the two lines below are what the app wrote before maps had several labels
            "groups": first["groups"] if first else {},
            "result": m["results"].get(compare_key(first["name"], None)) if first else None}
    path = folder / "RESULTS" / GROUPS_FILE
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def tidy_only(only, layers: list, by: str) -> dict | None:
    """"Only the wells where <label> is <group>", or None when that does not name a real group."""
    if not isinstance(only, dict):
        return None
    lay = next((x for x in layers if x["name"] == only.get("layer") and x["name"] != by), None)
    if lay is None or only.get("value") not in lay["groups"]:
        return None
    return {"layer": lay["name"], "value": only["value"]}


def comparison_files(folder: Path, kind: str, sub: str | None = None) -> Path:
    """The comparison's Excel file. The first label with every well keeps the usual place;
    any other comparison gets a folder of its own, so none replaces another."""
    base = folder / "RESULTS"
    if sub:
        sub = re.sub(r"[^A-Za-z0-9 _.,()=-]+", "_", sub.replace(" | ", ", ")).strip(" .")[:80]
        base = base / "comparisons" / (sub or "other")
    return base / (f"{folder.name}_plate_comparison.xlsx" if kind == "wells" else "group_comparison.xlsx")


def compare_info(raw: str) -> dict:
    folder = clean_path(raw)
    books = plate_books(folder)
    if not books:
        raise Problem("There are no finished results in this folder yet. Analyze its movies first.")
    in_wells = sorted(r for r in books if WELL_RE.match(r))
    wells = sorted({WELL_RE.match(r)[1] + WELL_RE.match(r)[2] for r in in_wells})
    kind = "wells" if wells else "names"
    m = load_map(folder, kind)
    results = {}
    for key, res in m["results"].items():
        if res and Path(res.get("workbook", "")).is_file():
            res["stale"] = any(mtime(b) > mtime(Path(res["workbook"])) for b in books.values())
            results[key] = res
    by = m["by"] if m["by"] in [x["name"] for x in m["layers"]] else (m["layers"][0]["name"] if m["layers"] else None)
    only = tidy_only(m["only"], m["layers"], by) if by else None
    first = m["layers"][0] if m["layers"] else None
    return {"folder": str(folder), "kind": kind, "wells": wells,
            "rows": sorted({w[0] for w in wells}), "cols": sorted({w[1:] for w in wells}),
            "recordings": sorted(books), "pooled": len(in_wells) > len(wells),
            "n_recordings": len(in_wells),
            "left_out": sorted(set(books) - set(in_wells)) if wells else [],
            "layers": m["layers"], "plate": m["plate"], "plate_fields": PLATE_FIELDS,
            "by": by, "only": only, "results": results, "max_layers": MAP_LAYERS_MAX,
            "groups": first["groups"] if first and first["groups"] else None,
            "colours": GROUP_COLOURS,
            "result": results.get(compare_key(by, only)) if by else None}


def save_map(raw: str, layers, plate=None, by=None, only=None) -> dict:
    """Keep the plate map as it is on the screen (no comparison is made)."""
    folder = clean_path(raw)
    info = compare_info(str(folder))
    m = load_map(folder, info["kind"])
    m["layers"] = tidy_layers(layers)
    if plate is not None:
        m["plate"] = tidy_plate(plate)
    names = [x["name"] for x in m["layers"]]
    m["by"] = by if by in names else (names[0] if names else None)
    m["only"] = tidy_only(only, m["layers"], m["by"]) if m["by"] else None
    write_map(folder, info["kind"], m)
    return {"ok": True}


def other_maps(raw: str) -> list[dict]:
    """Plate maps of the other folders opened here, to start a new plate from."""
    here, out = clean_path(raw), []
    for f in known_folders():
        if f == here or not f.is_dir():
            continue
        m = load_map(f, "wells")
        if any(lay["groups"] for lay in m["layers"]):
            out.append({"path": str(f), "name": f.name, "layers": m["layers"],
                        "words": "; ".join(f"{lay['name']}: {', '.join(lay['groups'])}"
                                           for lay in m["layers"] if lay["groups"])})
    return out


def map_notes(m: dict, by: str, only: dict | None) -> list[tuple]:
    """Lines about the plate for the comparison workbook's Notes sheet."""
    out = [("Compared by", by)]
    if only:
        out.append(("Only the wells where", f"{only['layer']} is {only['value']}"))
    for lay in m["layers"]:
        if lay["groups"]:
            out.append((f"Plate map: {lay['name']}",
                        "; ".join(f"{g}: {', '.join(us)}" for g, us in lay["groups"].items())))
    out += [(f"Plate: {words.lower()}", m["plate"][k]) for k, words in PLATE_FIELDS if m["plate"].get(k)]
    return out


def comparison_warnings(books: list) -> list[str]:
    from pipeline.run_group import detection_of, read_summary
    out, dets, srcs = [], {}, set()
    for p in books:
        label, sig = detection_of(p)
        if sig is not None:
            dets.setdefault(sig, label)
        srcs.add(str(read_summary(p).get(("Events", "event_signal_source"))))
    if len(dets) > 1:
        out.append("These recordings were analyzed with different cell settings ("
                   + ", ".join(sorted(dets.values())) + "), which find different cells. "
                   "Analyze them all again with one setting before comparing.")
    if len(srcs - {"None"}) > 1:
        out.append("These recordings do not all measure firing the same way ("
                   + ", ".join(sorted(srcs - {"None"})) + "), so their numbers cannot be "
                   "compared. Were they filmed with different sensors?")
    return out


CLUMP_GRAPH_WORDS = [("Clumped", "How much of the cells sits in clumps"),
                     ("Field_covered_by_clumps", "How much of the picture is clumps"),
                     ("Field_covered_by_cell_material", "How crowded the picture is"),
                     ("Clumps_per_mm2", "Clumps per square millimetre"),
                     ("Typical_clump_size", "How wide a typical clump is"),
                     ("Analysed_cells_sitting_in_clumps", "Analyzed cells that sit in a clump")]


def compare(raw: str, groups: dict | None = None, layers=None, by=None, only=None, plate=None) -> dict:
    """Compare the groups of one label of the plate map, optionally only within one group
    of another label (for example WT against mutant, only on one coating)."""
    folder = clean_path(raw)
    info = compare_info(str(folder))
    kind = info["kind"]
    m = load_map(folder, kind)
    if layers is not None:
        m["layers"] = tidy_layers(layers)
        if plate is not None:
            m["plate"] = tidy_plate(plate)
    elif groups is not None:                   # the older call: one set of groups
        groups = tidy_groups(groups)
        flat = [u for us in groups.values() for u in us]
        if len(flat) != len(set(flat)):
            raise Problem("One well is in two groups. Each well can be in only one.")
        name = m["layers"][0]["name"] if m["layers"] else "Group"
        m["layers"] = [{"name": name, "groups": groups}, *m["layers"][1:]]
        by, only = name, None
    layer = next((x for x in m["layers"] if x["name"] == by), m["layers"][0] if m["layers"] else None)
    if layer is None:
        raise Problem("Put wells in at least two groups, and give each group a name.")
    by = layer["name"]
    only = tidy_only(only, m["layers"], by)
    groups = {g: list(us) for g, us in layer["groups"].items()}
    if only:
        keep = set(next(x for x in m["layers"] if x["name"] == only["layer"])["groups"][only["value"]])
        groups = {g: [u for u in us if u in keep] for g, us in groups.items()}
        groups = {g: us for g, us in groups.items() if us}
    if len(groups) < 2:
        raise Problem(f"Fewer than two groups have wells where {only['layer']} is {only['value']}."
                      if only else "Put wells in at least two groups, and give each group a name.")
    flat = [u for us in groups.values() for u in us]
    books = plate_books(folder)
    key = compare_key(by, only)
    usual = by == m["layers"][0]["name"] and not only
    out = comparison_files(folder, kind, None if usual else key)
    out.parent.mkdir(parents=True, exist_ok=True)
    names = list(groups)
    result = {"workbook": str(out), "names": names, "made": time.strftime("%Y-%m-%d %H:%M"),
              "counts": [len(groups[g]) for g in names], "graphs": [], "more_graphs": [],
              "clump_graphs": [], "clumping": None, "tables": [], "warnings": [], "stale": False,
              "key": key, "by": by, "only": only}
    if kind == "wells":
        unknown = sorted(set(flat) - set(info["wells"]))
        if unknown:
            raise Problem("These wells are not in this folder: " + ", ".join(unknown))
        argv = [env_python("analysis"), REPO / "tools" / "compare_plate.py", folder, "--out", out]
        for g, us in groups.items():
            argv += ["--group", f"{g}={','.join(us)}"]
        r = run_tool(argv, timeout=1800)
        if r.returncode != 0:
            log = r.stdout + r.stderr
            if "PermissionError" in log:
                raise Problem("The comparison file is open in Excel. Close it and compare again.")
            raise Problem("The comparison did not work:\n" + log[-1500:])
        # The clumping rows, and what the plate map says, go into the same workbook.
        argv = [env_python("analysis"), REPO / "tools" / "clumping.py", folder, "--into", out]
        for k, v in map_notes(m, by, only):
            argv += ["--note", f"{k}={v}"]
        r = run_tool(argv, timeout=3600)
        for ln in reversed(r.stdout.splitlines() if r.returncode == 0 else []):
            if ln.startswith("CLUMPING_JSON "):
                result["clumping"] = json.loads(ln[len("CLUMPING_JSON "):])
                break
        if result["clumping"] is None:
            result["warnings"].append("How clumped the cells are could not be added to this "
                                      "comparison. Everything else in it is complete.")
        graphs = out.parent / f"{folder.name}_graphs"
        pngs = sorted(graphs.glob("[0-9]*.png"))
        clump_files = set((result["clumping"] or {}).get("graphs") or [])
        used = []
        for p in pngs:
            if str(p) in clump_files:
                stem = p.stem.split("_", 1)[1]
                words = next((w for s, w in CLUMP_GRAPH_WORDS if stem.startswith(s)), stem.replace("_", " "))
                result["clump_graphs"].append({"title": words, "file": str(p)})
                used.append(p)
        for stem, words in HEADLINE_GRAPHS:
            for p in pngs:
                if p not in used and p.stem.split("_", 1)[1].startswith(stem):
                    result["graphs"].append({"title": words, "file": str(p)})
                    used.append(p)
        result["more_graphs"] = [{"title": p.stem.split("_", 1)[1].replace("_", " "), "file": str(p)}
                                 for p in pngs if p not in used]
        result["warnings"] += comparison_warnings(
            [p for rid, p in books.items() if WELL_RE.match(rid) and rid[:3] in flat])
    else:
        from pipeline.run_group import GroupError, build_comparison
        unknown = sorted(set(flat) - set(books))
        if unknown:
            raise Problem("These recordings are not in this folder: " + ", ".join(unknown))
        try:
            build_comparison([{"path": str(books[r]), "group": g, "label": r}
                              for g, rs in groups.items() for r in rs], out)
        except PermissionError:
            raise Problem("The comparison file is open in Excel. Close it and compare again.")
        except GroupError as exc:
            raise Problem(str(exc))
        for sheet in ("Contrast", "By group"):
            rows = read_sheet(out, sheet)
            if rows:
                result["tables"].append({
                    "title": {"Contrast": "The two groups side by side"}.get(sheet, sheet),
                    "head": ["" if h is None else str(h) for h in rows[0]],
                    "rows": [["" if v is None else (f"{v:.4g}" if isinstance(v, float) else str(v))
                              for v in r] for r in rows[1:] if any(v is not None for v in r)]})
    m["results"][key] = result
    m["by"], m["only"] = by, only
    write_map(folder, kind, m)
    return result


# ── Before filming: how clumped is this well? ───────────────────────────────
_FILE_PICKER = r"""
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
path = filedialog.askopenfilename(title=sys.argv[1], filetypes=[
    ("Pictures and movies", "*.tif *.tiff *.png *.jpg *.jpeg"), ("All files", "*.*")])
root.destroy()
sys.stdout.write(path or "")
"""


def pick_picture() -> dict:
    """A file dialog for the picture (or short movie) of a well."""
    try:
        r = subprocess.run([sys.executable, "-c", _FILE_PICKER, "Choose a picture or movie of the well"],
                           capture_output=True, text=True, timeout=900)
        return {"path": r.stdout.strip() or None}
    except Exception:
        return {"path": None}


def read_still(path: Path):
    """One picture from a file: the picture itself, or the average of a movie's first frames."""
    import numpy as np
    frames = used = 1
    try:
        if path.suffix.lower() in (".tif", ".tiff"):
            import tifffile
            with tifffile.TiffFile(str(path)) as tif:
                frames = len(tif.pages)
                used = min(frames, 100)
                img = np.asarray(tif.asarray(key=range(used)) if used > 1 else tif.asarray(key=0), np.float64)
            if used > 1 and img.ndim == 3:
                img = img.mean(axis=0)
            elif img.ndim == 3 and img.shape[-1] in (3, 4):          # a colour picture
                img = img[..., :3].mean(axis=-1)
        else:
            from PIL import Image
            with Image.open(path) as im:
                img = np.asarray(im if im.mode in ("L", "I", "I;16", "F") else im.convert("L"), np.float64)
    except Problem:
        raise
    except Exception as exc:
        raise Problem(f"That file could not be read as a picture ({type(exc).__name__}).")
    if img.ndim != 2 or min(img.shape) < 64:
        raise Problem("That file is not a picture this check can read.")
    if max(img.shape) > 8192:
        raise Problem("That picture is too large for this check (more than 8192 pixels across).")
    return img, frames, used


def png_url(arr, mode: str) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(arr, mode).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def clump_context(um: float) -> list[dict]:
    """The recordings already analyzed on this computer at about the same magnification:
    how clumped each one was and how its cells fired, to judge a new picture against."""
    import clumping as tool
    head, crowd, out = tool.MEASURES[0], tool.MEASURES[2], []
    try:
        skip = example_folder().resolve()          # pretend movies say nothing about real wells
    except Problem:
        skip = None
    for f in known_folders():
        data = _clump_read(f) if f.is_dir() and f != skip else None
        if not data:
            continue
        try:
            recs = {r["id"]: r for r in recordings(str(f))["recordings"]}
        except Exception:
            recs = {}
        for rid, r in (data.get("recordings") or {}).items():
            v = r.get("values") or {}
            if not r.get("used") or v.get(head) is None or not r.get("um_per_px"):
                continue
            if abs(r["um_per_px"] / um - 1) > 0.15:           # another magnification
                continue
            tiles = {t["label"]: _num(t["value"]) for t in (recs.get(rid) or {}).get("tiles", [])}
            out.append({"folder": f.name, "rec": rid, "clumped": v[head], "covered": v.get(crowd),
                        "cells": tiles.get("Cells"), "active": tiles.get("Fired at least once"),
                        "together": tiles.get("Togetherness")})
    return out


def known_pixel_sizes() -> list[dict]:
    """Pixel sizes this computer has already seen: in the cell settings and in analyzed folders."""
    out, seen = [], set()

    def add(um, name):
        if um and round(float(um), 3) not in seen and len(out) < 5:
            seen.add(round(float(um), 3))
            out.append({"name": name, "um_per_px": round(float(um), 4)})
    try:
        skip = example_folder().resolve()
    except Problem:
        skip = None
    for f in known_folders():
        data = _clump_read(f) if f.is_dir() and f != skip else None
        for um in (data or {}).get("pixel_sizes") or []:
            add(um, f"as in {f.name}")
    for p in detection_profiles.load_all():
        add(p.get("um_per_px"), p["name"])
    return out


def clump_check(raw: str, um_per_px=None) -> dict:
    """How clumped the cells in one picture are, before any movie of the well is analyzed."""
    import numpy as np
    import clumping as tool
    path = clean_path(raw)
    if not path.is_file() or path.suffix.lower() not in PICTURE_TYPES:
        raise Problem("Choose a picture (.tif, .png or .jpg) or a .tif movie of the well.")
    um, source = None, ""
    if path.suffix.lower() in (".tif", ".tiff"):
        try:
            from apply_cell_rule import pixel_size_from_tif
            um, source = float(pixel_size_from_tif(path)[0]), "read from the file"
        except Exception:
            um = None
    if not um:
        try:
            um = float(um_per_px)
            source = "typed in"
        except (TypeError, ValueError):
            um = None
        if not um or not (0.05 <= um <= 20):
            return {"need_pixel_size": True, "name": path.name, "path": str(path), "sizes": known_pixel_sizes()}
    img, frames, used = read_still(path)
    flat, clump, raw_counts = tool.measure_picture(img, um)
    vals = tool.pooled([raw_counts])
    k = max(1, -(-max(img.shape) // 1024))
    f = flat[::k, ::k]
    lo, hi = np.percentile(f, [1, 99.7])
    grey = (np.clip((f - lo) / (hi - lo + 1e-9), 0, 1) * 255).astype(np.uint8)
    head, crowd = tool.MEASURES[0], tool.MEASURES[2]
    return {"name": path.name, "path": str(path), "um_per_px": round(um, 4), "um_source": source,
            "frames": frames, "frames_used": used, "width": int(img.shape[1]), "height": int(img.shape[0]),
            "field_um": [round(img.shape[1] * um), round(img.shape[0] * um)],
            "clumped": tool.clean(vals[head]), "covered": tool.clean(vals[crowd]),
            "clumps": raw_counts["n_clumps"], "per_mm2": tool.clean(vals[tool.MEASURES[3]]),
            "size": tool.clean(vals[tool.MEASURES[4]]),
            "picture": png_url(grey, "L"), "mask": png_url(tool.mask_image(clump[::k, ::k]), "RGBA"),
            "context": clump_context(um), "limit": load_state().get("clump_limit")}


def set_clump_limit(value) -> dict:
    """The person's own cut-off: above this share of clumped cells, a well is flagged."""
    try:
        v = float(value)
        v = v if 0 <= v <= 100 else None
    except (TypeError, ValueError):
        v = None
    update_state(clump_limit=v)
    return {"limit": v}


# ── Cell settings (detection profiles) ──────────────────────────────────────
def profiles() -> list[dict]:
    return [{**{k: p[k] for k in ("name", "cell_size", "cell_size_unit", "cellprob_threshold",
                                  "flow_threshold", "image", "min_cell_diameter_um", "um_per_px")},
             "builtin": p["builtin"], "notes": p.get("notes", ""),
             "words": detection_profiles.describe(p)} for p in detection_profiles.load_all()]


def save_profile(p: dict, overwrite: bool) -> list[dict]:
    try:
        detection_profiles.save(p, overwrite=bool(overwrite))
    except ValueError as exc:
        raise Problem(str(exc))
    return profiles()


def delete_profile(name: str) -> list[dict]:
    try:
        detection_profiles.delete(detection_profiles.find(name))
    except (ValueError, OSError) as exc:
        raise Problem(str(exc))
    return profiles()


PREVIEW_AREAS = [
    {"key": "small", "words": "A small area in the middle", "mac": "about 20 seconds", "pc": "about 3 minutes"},
    {"key": "quarter", "words": "The middle quarter", "mac": "under a minute", "pc": "about 10 minutes"},
    {"key": "whole", "words": "The whole picture", "mac": "1 to 2 minutes", "pc": "about 40 minutes"},
]


def preview_movies(raw: str) -> dict:
    folder = clean_path(raw)
    return {"movies": [p.name for p in movie_files(folder)],
            "areas": [{"key": a["key"], "words": a["words"], "time": a["mac" if IS_MAC else "pc"]}
                      for a in PREVIEW_AREAS], "default_area": "whole" if IS_MAC else "small"}


def preview(raw: str, movie: str, p: dict, area: str, fps=None) -> dict:
    """Try cell settings on one movie: a picture with the outlines, and what was found."""
    import numpy as np
    from PIL import Image
    folder = clean_path(raw)
    tif = folder / Path(movie).name
    if not is_tif(tif):
        raise Problem("Choose a movie to try the settings on.")
    errs = detection_profiles.validate({**p, "name": p.get("name") or "preview"})
    if errs:
        raise Problem(" ".join(errs))
    out = Path(tempfile.gettempdir()) / f"cnp_preview_{os.getpid()}_{threading.get_ident()}.npz"
    argv = [env_python("suite2p"), REPO / "tools" / "preview_detection.py", tif, "--out", out,
            "--area", area if area in ("small", "quarter", "whole") else "small",
            "--diameter-um" if p["cell_size_unit"] == "um" else "--diameter", float(p["cell_size"]),
            "--cellprob-threshold", float(p["cellprob_threshold"]),
            "--flow-threshold", float(p["flow_threshold"]), "--img", p["image"],
            "--min-cell-um", float(p.get("min_cell_diameter_um", 8.0))]
    if p.get("um_per_px"):
        argv += ["--um-per-px", float(p["um_per_px"])]
    if fps:
        argv += ["--fps", float(fps)]
    try:
        r = run_tool(argv, timeout=7200)
        if r.returncode != 0 or not out.is_file():
            raise Problem("The preview did not work:\n" + (r.stdout + r.stderr)[-1200:])
        summary = json.loads(r.stdout.strip().splitlines()[-1])
        with np.load(out) as d:
            img, lab = d["image"].astype(np.float64), d["labels"]
            below = d["below"] if "below" in d.files else np.array([], int)
    finally:
        out.unlink(missing_ok=True)
    lo, hi = np.percentile(img, [1, 99.5])
    g = np.clip((img - lo) / max(hi - lo, 1e-9), 0, 1)
    scale = max(1, 768 // max(lab.shape))
    rgb = (np.stack([g, g, g], axis=-1) * 255).astype(np.uint8)
    if scale > 1:
        rgb = rgb.repeat(scale, axis=0).repeat(scale, axis=1)
        lab = lab.repeat(scale, axis=0).repeat(scale, axis=1)
    edge = np.zeros(lab.shape, bool)
    for ax in (0, 1):
        for sh in (1, -1):
            edge |= (lab != np.roll(lab, sh, axis=ax)) & (lab > 0)
    rgb[edge] = (255, 150, 30)
    if below.size:
        rgb[edge & np.isin(lab, below)] = (80, 140, 255)
    rad = max(1.0, summary["diameter_px"] * scale / 2)
    c = int(rad) + 6
    yy, xx = np.ogrid[:lab.shape[0], :lab.shape[1]]
    rgb[np.abs(np.hypot(yy - c, xx - c) - rad) < 0.9] = (0, 220, 255)
    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, "PNG")
    return {"summary": summary,
            "picture": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}


# ── Small things ────────────────────────────────────────────────────────────
def allowed(path: Path) -> bool:
    """Only files inside a folder the person opened here, or inside the install."""
    path = path.resolve()
    roots = [*known_folders(), install_dir()]
    return any(root == path or root in path.parents for root in roots)


def open_path(raw: str) -> dict:
    path = clean_path(raw)
    if not path.exists() or not allowed(path):
        raise Problem("That file or folder is not there any more.")
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", str(path)])
    return {"ok": True}


def reveal(path: Path) -> None:
    if IS_MAC:
        subprocess.Popen(["open", "-R", str(path)])
    elif os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])


def save_picture(raw: str, name: str, data: str) -> dict:
    """Keep a picture drawn in the app as a .png in RESULTS/pictures, and show it."""
    folder = clean_path(raw)
    head = "data:image/png;base64,"
    if not allowed(folder) or not str(data).startswith(head) or len(data) > 60_000_000:
        raise Problem("That picture could not be saved.")
    png = base64.b64decode(data[len(head):])
    if not png.startswith(b"\x89PNG"):
        raise Problem("That picture could not be saved.")
    name = re.sub(r"[^A-Za-z0-9 _.()-]+|\.{2,}", "_", str(name or "picture")).strip(" .")[:80] or "picture"
    out_dir = folder / "RESULTS" / "pictures"
    out_dir.mkdir(parents=True, exist_ok=True)
    out, k = out_dir / f"{name}.png", 1
    while out.exists():
        k += 1
        out = out_dir / f"{name} ({k}).png"
    out.write_bytes(png)
    reveal(out)
    return {"path": str(out), "name": out.name}


def report(raw: str) -> dict:
    """One page about the whole folder: every recording, its cautions, and the comparison."""
    import plate_report as report_maker
    folder = clean_path(raw)
    recs = recordings(str(folder))["recordings"]
    if not any(r["analyzed"] for r in recs):
        raise Problem("Nothing in this folder has been analyzed yet.")
    info = compare_info(str(folder))
    per = dict(load_state().get("folders", {}).get(str(folder), {}))
    per["sensor"] = next((x["name"] for x in SENSORS if x["key"] == per.get("sensor")), per.get("sensor"))
    try:
        clump = clumping(str(folder))
    except Problem:
        clump = None
    html = report_maker.build(folder, recs, info, per, version(), clump)
    out = folder / "RESULTS" / f"{folder.name}_report.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(html, encoding="utf-8")
    import webbrowser
    webbrowser.open(out.as_uri())
    return {"path": str(out)}


def png_file(raw: str) -> bytes:
    path = clean_path(raw)
    if path.suffix.lower() != ".png" or not path.is_file() or not allowed(path):
        raise Problem("That picture is not there any more.")
    return path.read_bytes()


_PICKER = r"""
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
path = filedialog.askdirectory(title=sys.argv[1]); root.destroy()
sys.stdout.write(path or "")
"""


def pick_folder() -> dict:
    """A folder dialog, for when the app's own window cannot show one (browser, Windows)."""
    try:
        r = subprocess.run([sys.executable, "-c", _PICKER, "Choose the folder with your movies"],
                           capture_output=True, text=True, timeout=900)
        return {"path": r.stdout.strip() or None}
    except Exception:
        return {"path": None}


_classic = {"proc": None, "port": None}


def classic_page() -> dict:
    """Start the older page (it holds the rarely used tools) and open it in the browser."""
    import socket
    import webbrowser
    if _classic["proc"] is None or _classic["proc"].poll() is not None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        _classic["proc"] = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(REPO / "gui" / "app.py"),
             "--server.address", "localhost", "--server.port", str(port),
             "--server.headless", "true", "--client.toolbarMode", "minimal",
             "--browser.gatherUsageStats", "false"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=tool_env())
        _classic["port"] = port
        time.sleep(4)
    webbrowser.open(f"http://localhost:{_classic['port']}")
    return {"ok": True}


def shut_down() -> None:
    p = _classic["proc"]
    if p is not None and p.poll() is None:
        p.terminate()

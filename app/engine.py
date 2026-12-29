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
for _p in (REPO, REPO / "tools", REPO / "app"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import detection_profiles  # noqa: E402
import trim_start  # noqa: E402
import methods_text  # noqa: E402
import plan as planning  # noqa: E402
import wellcheck  # noqa: E402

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
    trimmed = trim_start.trimmed_seconds(folder)
    per = dict(load_state().get("folders", {}).get(str(folder), {}))
    last = read_run(folder) or {}
    if trimmed is not None:      # copies without their start: the choices of the whole movies
        whole = dict(load_state().get("folders", {}).get(str(folder.parent), {}))
        per = {**{k: whole.get(k) for k in ("sensor", "profile")}, **{k: v for k, v in per.items() if v}}
        per.pop("skip_start", None)
        last = last or read_run(folder.parent) or {}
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
            "trimmed": trimmed, "whole": str(folder.parent) if trimmed is not None else None,
            "skip_start": per.get("skip_start") or None,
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


def skip_seconds(value) -> float | None:
    """The seconds to leave out at the start of every movie, or None for the whole movie."""
    if value in (None, "", 0, "0", False):
        return None
    try:
        return trim_start.check_seconds(value)
    except trim_start.TrimProblem as e:
        raise Problem(str(e))


def analyze_argv(folder: Path, sensor: str, profile: str, *, dry_run=False, force=False,
                 delete_bin=False, fps=None, skip_start=None) -> list[str]:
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
    if skip_start and not dry_run:
        argv += ["--skip-start", f"{float(skip_start):g}"]
    return argv


def minutes_text(minutes: float) -> str:
    if minutes < 55:
        return f"about {max(5, round(minutes / 5) * 5)} minutes"
    hours = minutes / 60
    return f"about {hours:.0f} hour{'s' if round(hours) != 1 else ''}"


def check(raw: str, sensor: str, profile: str, force=False, fps=None, skip_start=None) -> dict:
    folder = clean_path(raw)
    skip = skip_seconds(skip_start)
    if skip and trim_start.trimmed_seconds(folder) is not None:
        raise Problem("The movies in this folder already have their start left out. Open the "
                      "folder they came from to leave out a different length.")
    r = run_tool(analyze_argv(folder, sensor, profile, dry_run=True, force=force, fps=fps))
    out = r.stdout + r.stderr
    rows = parse_check(out)
    short = []
    if skip:
        # A movie whose cells are found still has to be measured again without its start.
        copies = trim_start.folder_for(folder, skip)
        for x in rows:
            done = (copies / x["id"] / "suite2p" / "plane0" / f"{x['id']}_metrics.xlsx").is_file()
            if x["todo"] == "skip" and (force or not done):
                x["todo"] = "trim"
            if x["sec"] is not None and x["sec"] - skip < trim_start.MIN_LEFT_S:
                short.append(x["id"])
    todo = [x for x in rows if x["todo"] != "skip"]
    res = {"ok": r.returncode == 0, "rows": rows, "todo": len(todo), "details": out[-6000:],
           "problem": None, "warnings": [], "time": None, "skip_start": skip,
           "results_folder": str(trim_start.folder_for(folder, skip)) if skip and any(
               trim_start.folder_for(folder, skip).glob("*/suite2p/plane0/F.npy")) else None,
           "key": json.dumps([str(folder), sensor, profile, bool(force), fps, skip])}
    if r.returncode != 0:
        res["problem"] = ("These files do not say how fast they were filmed. Open \"More "
                          "options\", type the frames per second, and the check runs again."
                          if "NO RATE" in out else
                          "The check found a problem with this folder. The details are below.")
        return res
    long = [x for x in todo if x["todo"] != "trim"]      # finding cells is the slow part
    if long and sum(x["frames"] for x in long) / len(long) >= 1000:
        per_1800 = 5.5 if IS_MAC else 45.0          # one 3-minute, 1024 x 1024 movie
        res["time"] = minutes_text(sum(x["frames"] for x in long) / 1800 * per_1800)
    if short:
        res["warnings"].append(
            f"{len(short)} of these movies ({', '.join(short[:6])}{', ...' if len(short) > 6 else ''}) "
            f"are too short to leave out {skip:g} seconds: at least {trim_start.MIN_LEFT_S:g} seconds "
            "must remain. They will be reported as not done.")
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


def start(raw: str, sensor: str, profile: str, force=False, delete_bin=True, fps=None,
          skip_start=None) -> dict:
    folder = clean_path(raw)
    if run_alive(read_run(folder)):
        raise Problem("This folder is already being analyzed.")
    skip = skip_seconds(skip_start)
    if skip and trim_start.trimmed_seconds(folder) is not None:
        raise Problem("The movies in this folder already have their start left out. Open the "
                      "folder they came from to leave out a different length.")
    argv = analyze_argv(folder, sensor, profile, force=force, delete_bin=delete_bin, fps=fps,
                        skip_start=skip)
    copies = trim_start.folder_for(folder, skip) if skip else None
    results = folder / "RESULTS"
    results.mkdir(exist_ok=True)
    kw = {"creationflags": 0x00000200 | 0x08000000} if os.name == "nt" else {"start_new_session": True}
    with open(results / RUN_LOG, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, cwd=str(REPO), env=tool_env(), **kw)
    (results / RUN_STATE).write_text(json.dumps(
        {"pid": proc.pid, "argv": argv, "t0": time.time(),
         "started": time.strftime("%Y-%m-%d %H:%M"), "sensor": sensor, "profile": profile,
         "skip_start": skip, "results_folder": str(copies) if copies else None}))
    remember_folder(folder, sensor=sensor, profile=profile, skip_start=skip)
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


def queue_add(raw: str, sensor: str, profile: str, force=False, delete_bin=True, fps=None,
              skip_start=None) -> list[dict]:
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
                           "force": bool(force), "delete_bin": bool(delete_bin), "fps": fps,
                           "skip_start": skip_seconds(skip_start)})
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


def stage1_place(heads) -> tuple[int, int, str]:
    """(place, total, id) of the movie stage 1 is on, from its "[i/N] id" headings.

    After a freeze stage 1 starts again and numbers only the movies still to do
    ("[1/2]" where it said "[2/3]"). The movies no longer listed are done, so the place is
    counted against the largest total seen. Without a restart this is the heading itself."""
    i, n, rid = heads[-1]
    total = max(int(x) for _i, x, _rid in heads)
    return total - int(n) + int(i), total, rid


def run_progress(log: str) -> tuple[float, str]:
    s2 = S23_HEAD.findall(log)
    if s2:
        i, n, rid = s2[-1]
        return 0.8 + 0.2 * (int(i) - 1) / int(n), f"Measuring activity: {rid} ({i} of {n})"
    s1 = S1_HEAD.findall(log)
    if s1:
        i, n, rid = stage1_place(s1)
        return 0.8 * (i - 1) / n, f"Finding the cells: {rid} ({i} of {n})"
    return 0.0, "Getting ready"


def run_status(folder: Path | str, brief=False) -> dict:
    folder = clean_path(str(folder))
    state = read_run(folder)
    if not state:
        return {"state": "none"}
    alive = run_alive(state)
    out = {"state": "running" if alive else "ended", "started": state.get("started"),
           "sensor": state.get("sensor"), "profile": state.get("profile"),
           "skip_start": state.get("skip_start")}
    if state.get("results_folder") and any(Path(state["results_folder"]).glob("*/suite2p/plane0/F.npy")):
        out["results_folder"] = state["results_folder"]
        out["results_name"] = Path(state["results_folder"]).name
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
                "at the start, do not trust a burst at 0 seconds. To measure without the start, "
                "open \"More options\" under \"Analyze my movies\" and leave out the first "
                "20 to 30 seconds.")
    return None


def fade_end(times, seconds: float) -> float | None:
    """Where a burst of firing at the very start of a movie is over, in seconds; None when
    the movie does not start with one (the same rule as the caution above).

    Counted from the firing times alone: the second by which 90% of the firings above the
    movie's usual rate have happened."""
    import numpy as np
    t = np.sort(np.asarray(times, float))
    if seconds < 90 or not len(t):
        return None
    n_early = int((t < 30).sum())
    late = float((t >= 30).sum()) / (seconds - 30.0)
    if n_early < 20 or n_early / 30.0 < 2 * late:
        return None
    grid = np.arange(1, 61)
    excess = np.searchsorted(t, grid, side="left") - late * grid      # firings so far, above the usual rate
    if excess.max() <= 0:
        return None
    return float(grid[int(np.argmax(excess >= 0.9 * excess.max()))])


def suggest_skip(raw: str) -> dict:
    """How many seconds to leave out at the start of this folder's movies, from when their
    cells fired in the results that are already there."""
    import math
    folder = clean_path(raw)
    if trim_start.trimmed_seconds(folder) is not None:
        raise Problem("These movies already have their start left out. Open the folder they came from.")
    books = plate_books(folder)
    if not books:
        raise Problem("Analyze the movies once first: the suggestion comes from when their cells fired.")
    movies, short, unread = [], 0, 0
    for rid, book in sorted(books.items()):
        try:
            d = viewer_data(book.parent)
        except Problem:
            unread += 1
            continue
        seconds = d["dff"].shape[1] / float(d["fps"])
        if seconds < 90:
            short += 1
            continue
        movies.append({"id": rid, "end": fade_end(d["event_times"], seconds)})
    hit = sorted(m["end"] for m in movies if m["end"] is not None)
    out = {"seconds": None, "movies": movies, "judged": len(movies), "with_burst": len(hit)}
    if not movies:
        out["words"] = ("These movies are shorter than 90 seconds. That is too short to tell a burst at the "
                        "start from the rest of the movie." if short else
                        "The firing times of these movies could not be read.")
    elif not hit:
        out["words"] = (f"None of the {len(movies)} movies starts with a burst of firing, so there is nothing "
                        "to leave out.")
    else:
        worst = hit[max(0, math.ceil(0.9 * len(hit)) - 1)]          # ignore the one or two slowest
        out["seconds"] = int(min(60, max(5, 5 * math.ceil((worst + 2) / 5))))
        out["words"] = (f"{len(hit)} of {len(movies)} movies start with a burst of firing. In "
                        + ("it" if len(hit) == 1 else "nearly all of them it")
                        + f" is over after about {worst:.0f} seconds, so {out['seconds']} seconds is suggested. "
                        "Look at a few traces first: leave the start out only if they slope down there.")
    return out


# ── Recordings that stand out from the rest of their plate ──────────────────
def book_tables(book: Path) -> dict:
    """A recording workbook's technical sheets as look-up tables, read once and kept:
    {"summary": {(section, metric): value}, "prov": {field: value}, "first_burst": seconds or None}."""
    def make():
        import openpyxl
        wb = openpyxl.load_workbook(book, read_only=True, data_only=True)
        try:
            summary, prov, first = {}, {}, None
            if "Summary" in wb.sheetnames:
                for r in wb["Summary"].iter_rows(min_row=2, values_only=True):
                    if r and len(r) >= 3 and r[0] is not None:
                        summary[(str(r[0]), str(r[1]))] = r[2]
            if "Provenance" in wb.sheetnames:
                for r in wb["Provenance"].iter_rows(min_row=2, values_only=True):
                    if r and len(r) >= 2 and r[0] is not None:
                        prov[str(r[0])] = r[1]
            if "Group Events (bursts)" in wb.sheetnames:
                rows = list(wb["Group Events (bursts)"].iter_rows(values_only=True))
                if len(rows) > 1 and "time_seconds" in rows[0]:
                    c = rows[0].index("time_seconds")
                    times = [t for t in (_num(r[c]) for r in rows[1:] if len(r) > c) if t is not None]
                    first = min(times) if times else None
            return {"summary": summary, "prov": prov, "first_burst": first}
        finally:
            wb.close()
    return cached(("tables", str(book)), mtime(book), make)


def check_facts(book: Path) -> dict:
    """The few numbers app/wellcheck.py judges a recording by. Nothing is measured again
    beyond two averages of the brightness traces Suite2p already wrote."""
    import numpy as np
    plane0, t = book.parent, book_tables(book)
    get = lambda section, metric: _num(t["summary"].get((section, metric)))
    fps, minutes = get("Recording", "fps"), get("Recording", "duration_min")
    out = {"cells": get("Recording", "n_cells_analyzed"),
           "flash": get("Event amplitude (active,dF/F0)", "median"),
           "first_burst": t["first_burst"], "seconds": minutes * 60 if minutes else None,
           "contrast": None, "drop": None}
    try:
        F = np.load(plane0 / "F.npy", mmap_mode="r")
        Fneu = np.load(plane0 / "Fneu.npy", mmap_mode="r")
        cell = np.flatnonzero(np.load(plane0 / "iscell.npy")[:, 0] > 0.5)
        if len(cell):
            f = np.asarray(F[cell], float)
            inside, ring = f.mean(1), np.asarray(Fneu[cell], float).mean(1)
            ok = ring > 0
            if ok.any():
                out["contrast"] = float(np.median(inside[ok] / ring[ok]))
            if fps and f.shape[1] / fps >= wellcheck.FADE_MIN_S:
                whole = f.mean(0)                       # the cells' average brightness, frame by frame
                at0 = float(np.median(whole[:max(1, int(round(2 * fps)))]))
                later = float(np.median(whole[int(round(20 * fps)):int(round(30 * fps))]))
                if at0 > 0:
                    out["drop"] = 1 - later / at0
    except Exception:
        pass                                            # no traces to read: those two hints are skipped
    return out


def suspects(raw: str) -> dict:
    """Recordings of this folder worth a second look before comparing, with the reason in
    plain words. A hint, not a verdict: nothing is left out or changed here."""
    folder = clean_path(raw)
    facts = {}
    for rid, book in sorted(plate_books(folder).items()):
        try:
            facts[rid] = cached(("check", str(book)), (mtime(book), mtime(book.parent / "F.npy")),
                                lambda b=book: check_facts(b))
        except Exception:
            continue
    hints = wellcheck.judge(facts)
    units = {}
    for rid, found in hints.items():
        m = WELL_RE.match(rid)
        for h in found:
            units.setdefault(m[1] + m[2] if m else rid, []).append(
                {**h, "rec": rid, "reason": wellcheck.REASON.get(h["kind"])})
    return {"folder": str(folder), "recordings": hints, "units": units, "judged": len(facts),
            "enough": len(facts) >= wellcheck.FEWEST, "fewest": wellcheck.FEWEST}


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


def tidy_excluded(excluded) -> dict:
    """Wells (or recordings) left out of every comparison on purpose: {name: reason}."""
    out = {}
    for unit, why in (excluded.items() if isinstance(excluded, dict) else []):
        unit = str(unit).strip()
        if unit and len(out) < 400:
            out[unit] = " ".join(str(why or "").split())[:120]
    return out


def excluded_words(excluded: dict) -> str:
    return "; ".join(f"{u} ({why or 'no reason given'})" for u, why in excluded.items())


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
    if not saved and trim_start.trimmed_seconds(folder) is not None:
        # Movies with their start left out: begin with the plate map of the whole movies.
        try:
            whole = json.loads((folder.parent / "RESULTS" / GROUPS_FILE).read_text(encoding="utf-8"))
        except Exception:
            whole = {}
        if whole.get("kind") == kind:
            saved = {k: whole.get(k) for k in ("kind", "layers", "groups", "plate", "excluded")}
    layers, results = saved.get("layers"), dict(saved.get("results") or {})
    if layers is None:
        layers = [{"name": "Group", "groups": saved["groups"]}] if saved.get("groups") else []
        if saved.get("result"):
            results[compare_key("Group", None)] = saved["result"]
    return {"layers": tidy_layers(layers), "plate": tidy_plate(saved.get("plate")),
            "excluded": tidy_excluded(saved.get("excluded")),
            "by": saved.get("by"), "only": saved.get("only"), "results": results}


def write_map(folder: Path, kind: str, m: dict) -> None:
    names = {lay["name"] for lay in m["layers"]}
    m["results"] = {k: r for k, r in m["results"].items() if r.get("by", "Group") in names}
    first = m["layers"][0] if m["layers"] else None
    data = {"kind": kind, "layers": m["layers"], "plate": m["plate"],
            "excluded": m.get("excluded") or {}, "by": m.get("by"),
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
            "excluded": {u: why for u, why in m["excluded"].items() if u in (wells or books)},
            "by": by, "only": only, "results": results, "max_layers": MAP_LAYERS_MAX,
            "groups": first["groups"] if first and first["groups"] else None,
            "colours": GROUP_COLOURS,
            "result": results.get(compare_key(by, only)) if by else None}


def save_map(raw: str, layers, plate=None, by=None, only=None, excluded=None) -> dict:
    """Keep the plate map as it is on the screen (no comparison is made)."""
    folder = clean_path(raw)
    info = compare_info(str(folder))
    m = load_map(folder, info["kind"])
    m["layers"] = tidy_layers(layers)
    if plate is not None:
        m["plate"] = tidy_plate(plate)
    if excluded is not None:
        m["excluded"] = tidy_excluded(excluded)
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


def compare(raw: str, groups: dict | None = None, layers=None, by=None, only=None, plate=None,
            excluded=None) -> dict:
    """Compare the groups of one label of the plate map, optionally only within one group
    of another label (for example WT against mutant, only on one coating)."""
    folder = clean_path(raw)
    info = compare_info(str(folder))
    kind = info["kind"]
    m = load_map(folder, kind)
    if excluded is not None:
        m["excluded"] = tidy_excluded(excluded)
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
    # Wells marked as left out stay in the plate map, but take no part in the comparison.
    left_out = {u: m["excluded"][u] for us in groups.values() for u in us if u in m["excluded"]}
    groups = {g: [u for u in us if u not in left_out] for g, us in groups.items()}
    groups = {g: us for g, us in groups.items() if us}
    if len(groups) < 2:
        raise Problem("Without the wells you marked as left out, fewer than two groups have wells."
                      if left_out else
                      f"Fewer than two groups have wells where {only['layer']} is {only['value']}."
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
              "key": key, "by": by, "only": only, "excluded": left_out}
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
        if left_out:
            argv += ["--note", "Left out on purpose=" + excluded_words(left_out)
                     + ". These wells are not in this workbook."]
        cut = trim_start.trimmed_seconds(folder)
        if cut is not None:
            argv += ["--note", f"Start of the movies=The first {cut:g} s of every movie were left out "
                               "(tools/trim_start.py). Cells and pictures are those of the whole movies."]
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


# ── Comparisons where every sample has a partner: plates, and before/after ──
PAIRED_HEADLINES = [("Percent active", "How many cells fired"),
                    ("Average firing rate", "How often they fired"),
                    ("...and how big vs chance", "How much they fired together (above chance)"),
                    ("Network bursts", "How often the whole network fired at once"),
                    ("Clumped (", "How much of the cells sits in clumps")]
PAIRED_FOLDERS = {"plates": "Across plates", "change": "Before and after"}


def paired_root() -> Path:
    """Where comparisons of several plates are kept: they belong to no single plate."""
    return install_dir() / PAIRED_FOLDERS["plates"]


def file_name(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r'[^A-Za-z0-9 _.,()=+-]+', " ", text)).strip(" .")[:90] or "comparison"


def plate_summary(folder: Path) -> dict | None:
    """What the pages that compare whole folders need to know about one analyzed folder."""
    books = plate_books(folder)
    if not books:
        return None
    in_wells = sorted(r for r in books if WELL_RE.match(r))
    wells = sorted({WELL_RE.match(r)[1] + WELL_RE.match(r)[2] for r in in_wells})
    kind = "wells" if wells else "names"
    m = load_map(folder, kind)
    data = _clump_read(folder) or {}
    try:
        example = folder == example_folder().resolve()
    except Problem:
        example = False
    units = wells or sorted(books)
    return {"path": str(folder), "name": folder.name, "where": str(folder.parent), "kind": kind,
            "units": units, "recordings": len(books),
            "excluded": {u: why for u, why in m["excluded"].items() if u in units},
            "layers": [x for x in m["layers"] if len(x["groups"]) >= 1], "plate": m["plate"],
            "details": "; ".join(f"{words.lower()}: {m['plate'][k]}" for k, words in PLATE_FIELDS
                                 if m["plate"].get(k)),
            "um_per_px": (data.get("pixel_sizes") or [None])[0],
            "trimmed": trim_start.trimmed_seconds(folder), "example": example}


def paired_saved(kind: str, folder: Path | None = None) -> list[dict]:
    """Comparisons made earlier that are still on disk, newest first."""
    roots = [paired_root()] if kind == "plates" else \
        [f / "RESULTS" / "before and after" for f in ([folder] if folder else known_folders())]
    out = []
    for root in roots:
        for p in (root.glob("*/result.json") if root.is_dir() else []):
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if Path(r.get("workbook", "")).is_file():
                out.append(r)
    return sorted(out, key=lambda r: r.get("made", ""), reverse=True)[:12]


def paired_info() -> dict:
    folders = []
    for f in known_folders():
        s = plate_summary(f) if f.is_dir() else None
        if s:
            folders.append(s)
    return {"folders": folders, "plates": paired_saved("plates"), "change": paired_saved("change"),
            "min_pairs": 3}


def _same_scale(sums: list[dict]) -> list[str]:
    out = []
    ums = [(s["name"], s["um_per_px"]) for s in sums if s["um_per_px"]]
    if ums and max(u for _, u in ums) / min(u for _, u in ums) > 1.15:
        out.append("These folders were not filmed at the same magnification ("
                   + ", ".join(f"{n}: {u:g} µm per pixel" for n, u in ums) + "). A stronger objective "
                   "sees fewer and bigger cells, so their numbers cannot be set side by side.")
    cut = {s["trimmed"] for s in sums}
    if len(cut) > 1:
        out.append("These folders do not use the same part of their movies ("
                   + ", ".join(f"{s['name']}: " + ("whole movies" if s["trimmed"] is None
                                                   else f"first {s['trimmed']:g} s left out") for s in sums)
                   + "). Leave out the same number of seconds everywhere before comparing.")
    books = []
    for s in sums:
        books += list(plate_books(Path(s["path"])).values())[:2]
    return out + comparison_warnings(books)


def _layer(summary: dict, name: str) -> dict | None:
    return next((x for x in summary["layers"] if x["name"].lower() == str(name).lower()), None)


def _groups_of(summary: dict, by: str, only: dict | None) -> dict:
    lay = _layer(summary, by)
    if lay is None:
        raise Problem(f"{summary['name']} has no label called \"{by}\" in its plate map. Open it, "
                      "go to \"Compare my groups\" and say what is in each well.")
    groups = {g: [u for u in us if u not in summary["excluded"]] for g, us in lay["groups"].items()}
    if only:
        other = _layer(summary, only.get("layer"))
        value = next((g for g in (other or {"groups": {}})["groups"]
                      if g.lower() == str(only.get("value")).lower()), None)
        if value is None:
            raise Problem(f"{summary['name']} has no wells where {only.get('layer')} is {only.get('value')}.")
        keep = set(other["groups"][value])
        groups = {g: [u for u in us if u in keep] for g, us in groups.items()}
    return {g: us for g, us in groups.items() if us}


def run_paired(spec: dict, kind: str, extra: dict) -> dict:
    out = Path(spec["out"])
    out.mkdir(parents=True, exist_ok=True)
    spec_file = out / "spec.json"
    spec_file.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    r = run_tool([env_python("analysis"), REPO / "tools" / "paired_compare.py", spec_file], timeout=3600)
    text = r.stdout + r.stderr
    line = next((ln for ln in reversed(r.stdout.splitlines()) if ln.startswith(("PAIRED_JSON ", "PAIRED_PROBLEM "))), "")
    if line.startswith("PAIRED_PROBLEM "):
        raise Problem(line[len("PAIRED_PROBLEM "):])
    if r.returncode != 0 or not line:
        if "PermissionError" in text:
            raise Problem("The comparison file is open in Excel. Close it and compare again.")
        raise Problem("The comparison did not work:\n" + text[-1500:])
    res = json.loads(line[len("PAIRED_JSON "):])
    files = {g["measure"]: g["file"] for g in res["graphs"]}
    used, head, more = set(), [], []
    for start, words in PAIRED_HEADLINES:
        row = next((x for x in res["rows"] if x["measure"].startswith(start) and x["measure"] in files), None)
        if row:
            used.add(row["measure"])
            head.append({**row, "title": words, "file": files[row["measure"]]})
    for row in res["rows"]:
        if row["measure"] not in used:
            more.append({**row, "title": row["measure"], "file": files.get(row["measure"])})
    res.update(kind=kind, title=spec["title"], headline=head, more=more, **extra)
    res.pop("rows", None)
    res.pop("graphs", None)
    (out / "result.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


def across(folders, by: str, only=None) -> dict:
    """The same comparison on several plates, where a plate counts once."""
    paths = []
    for f in folders or []:
        p = clean_path(f)
        if p not in paths:
            paths.append(p)
    if len(paths) < 2:
        raise Problem("Choose at least two plates.")
    sums = []
    for p in paths:
        s = plate_summary(p) if p.is_dir() else None
        if s is None:
            raise Problem(f"{p.name} has no finished results any more.")
        sums.append(s)
    seen = {}
    for s in sums:                       # two folders with one name: say where each is
        seen.setdefault(s["name"], []).append(s)
    for name, same in seen.items():
        if len(same) > 1:
            for s in same:
                s["name"] = f"{name} ({Path(s['where']).name})"
    only = only if isinstance(only, dict) and only.get("layer") and only.get("value") else None
    spelled, per_plate = {}, []
    for s in sums:
        groups = _groups_of(s, by, only)
        per_plate.append({spelled.setdefault(g.lower(), g): us for g, us in groups.items()})
    shared = [g for g in spelled.values() if sum(1 for gp in per_plate if gp.get(g)) >= 2]
    if len(shared) < 2:
        raise Problem("These plates do not share two groups with the same name. "
                      + " ".join(f"{s['name']} has {', '.join(gp) or 'no groups'}." for s, gp in zip(sums, per_plate))
                      + " Give the groups the same names on every plate.")
    warnings, notes = _same_scale(sums), []
    for s in sums:
        try:
            clumping(s["path"])
        except Problem:
            warnings.append(f"How clumped the cells are could not be measured for {s['name']}.")
    batches = {}
    for s in sums:
        if s["plate"].get("batch"):
            batches.setdefault(s["plate"]["batch"].strip().lower(), []).append(s["name"])
    for text, names in batches.items():
        if len(names) > 1:
            warnings.append(f"{' and '.join(names)} have the same batch written down (\"{text}\"). Plates "
                            "from one batch are not independent repeats: a difference they share can come "
                            "from the batch instead of from the groups.")
    blank = [s["name"] for s in sums if not s["plate"].get("batch")]
    if blank:
        notes.append(f"No batch is written down for {', '.join(blank)}. Fill in \"About this plate\" under "
                     "\"Compare my groups\" so repeats from the same batch can be told apart.")
    by_name = _layer(sums[0], by)["name"]
    only_words = f"{only['layer']} = {only['value']}" if only else None
    title = f"{by_name}" + (f", {only_words}" if only_words else "") + f" across {len(sums)} plates"
    out = paired_root() / file_name(
        f"{by_name}{', ' + only_words if only_words else ''} - " + ", ".join(s["name"] for s in sums))
    spec = {"mode": "plates", "out": str(out), "title": file_name(title), "by": by_name, "only": only_words,
            "groups": shared,
            "plates": [{"name": s["name"], "folder": s["path"], "details": s["details"],
                        "left_out": s["excluded"],
                        "groups": {g: gp.get(g, []) for g in shared}} for s, gp in zip(sums, per_plate)]}
    for s in sums:
        if s["excluded"]:
            notes.append(f"Left out on purpose on {s['name']}: {excluded_words(s['excluded'])}.")
    return run_paired(spec, "plates", {
        "warnings": warnings, "notes": notes, "by": by_name, "only": only,
        "folders": [s["path"] for s in sums],
        "wells": {s["name"]: {g: len(gp.get(g, [])) for g in shared} for s, gp in zip(sums, per_plate)}})


def change(before: str, after: str, by=None, only=None) -> dict:
    """What changed between two movies of the same wells (before and after)."""
    if clean_path(before) == clean_path(after):
        raise Problem("Choose two different folders: one filmed before, one filmed after.")
    return series([{"folder": before, "label": "Before"}, {"folder": after, "label": "After"}], by, only)


SERIES_MAX = 8


def series(points, by=None, only=None) -> dict:
    """The same wells filmed two or more times: before and after, or a series of days."""
    pts = []
    for p in points or []:
        if not isinstance(p, dict) or not p.get("folder"):
            continue
        path = clean_path(p["folder"])
        if any(path == q["path"] for q in pts):
            raise Problem(f"{path.name} is there twice. Every time point needs a folder of its own.")
        pts.append({"path": path, "label": tidy_name(p.get("label"))[:16]})
    if len(pts) < 2:
        raise Problem("Choose at least two folders of the same wells: one filmed earlier, one later.")
    if len(pts) > SERIES_MAX:
        raise Problem(f"At most {SERIES_MAX} time points can be compared at once.")
    two = len(pts) == 2
    seen = set()
    for i, q in enumerate(pts):          # every time point gets a short name of its own
        label = q["label"] or (("Before", "After")[i] if two else f"Time {i + 1}")
        while label.casefold() in seen:
            label += " (2)"
        seen.add(label.casefold())
        q["label"] = label
    sums = []
    for q in pts:
        s = plate_summary(q["path"]) if q["path"].is_dir() else None
        if s is None:
            raise Problem(f"{q['path'].name} has no finished results. Analyze its movies first.")
        sums.append(s)
    first, last = sums[0], sums[-1]
    everywhere = [u for u in last["units"] if all(u in s["units"] for s in sums[:-1])]
    if not everywhere:
        raise Problem(f"No well of {last['name']} has the same name as a well of "
                      + (first["name"] if two else "every other folder")
                      + ". Wells are matched by name (B02 with B02), so the folders must hold the same wells.")
    left_out = {}
    for s in sums:
        left_out.update({u: why for u, why in s["excluded"].items() if u in everywhere})
    common = [u for u in everywhere if u not in left_out]
    if not common:
        raise Problem("Every well these folders share is marked as left out.")
    groups, by_name = None, None
    only = only if isinstance(only, dict) and only.get("layer") and only.get("value") else None
    if by:
        src = next((s for s in reversed(sums) if _layer(s, by)), None)
        if src is None:
            raise Problem(f"None of these folders has a label called \"{by}\" in its plate map.")
        groups = {g: [u for u in us if u in common] for g, us in _groups_of(src, by, only).items()}
        groups = {g: us for g, us in groups.items() if us}
        by_name = _layer(src, by)["name"]
        if not groups:
            raise Problem("None of the wells in these groups is in every folder.")
    warnings, notes = _same_scale(sums), []
    for s in sums:
        try:
            clumping(s["path"])
        except Problem:
            warnings.append(f"How clumped the cells are could not be measured for {s['name']}.")
    missing = sorted(set().union(*[set(s["units"]) for s in sums]) - set(everywhere))
    if missing:
        warnings.append(f"{len(missing)} well{'s are' if len(missing) != 1 else ' is'} not in "
                        f"{'both' if two else 'every one'} of the folders and left out: "
                        f"{', '.join(missing[:12])}{', ...' if len(missing) > 12 else ''}.")
    if left_out:
        notes.append(f"Left out on purpose: {excluded_words(left_out)}.")
    if two:
        title = f"{last['name']} against {first['name']}"
        sub = f"after {first['name']}"
    else:
        title = f"{last['name']} over {len(sums)} time points"
        sub = f"{len(sums)} time points from {first['name']}"
    out = pts[-1]["path"] / "RESULTS" / "before and after" / file_name(sub + (f", by {by_name}" if by_name else ""))
    spec = {"mode": "change", "out": str(out), "title": file_name(title), "by": by_name, "groups": groups,
            "left_out": left_out,
            "points": [{"label": q["label"], "name": s["name"], "folder": s["path"]} for q, s in zip(pts, sums)]}
    return run_paired(spec, "change", {
        "warnings": warnings, "notes": notes, "by": by_name, "only": only,
        "before": first["path"], "after": last["path"], "before_name": first["name"], "after_name": last["name"],
        "points": [{"path": s["path"], "name": s["name"], "label": q["label"]} for q, s in zip(pts, sums)]})


# ── Pictures of the graphs, made for slides ─────────────────────────────────
# ── The methods text ────────────────────────────────────────────────────────
def env_version(env: str, package: str) -> str | None:
    """The version of a package in one of the install's environments, from its folder name."""
    base = conda_base() / "envs" / env
    for pattern in (f"lib/python*/site-packages/{package}-*.dist-info", f"Lib/site-packages/{package}-*.dist-info"):
        for p in sorted(base.glob(pattern)):
            return p.name[len(package) + 1:-len(".dist-info")]
    return None


def template_constants() -> tuple[str, dict]:
    """The analysis notebook's fingerprint (as each run's Provenance records it) and the
    few fixed counts in it that a methods text states."""
    import hashlib
    raw = (REPO / "pipeline" / "event_analysis_template.ipynb").read_bytes()
    cells = json.loads(raw)["cells"]
    src = "\n".join(c["source"] if isinstance(c["source"], str) else "".join(c["source"])
                    for c in cells if c.get("cell_type") == "code")
    found = {}
    for name in ("n_sttc_shuffles", "n_network_shuffles", "network_sig_percentile", "baseline_percentile"):
        m = re.search(rf"^\s*{name}\s*=\s*([0-9]+)\b", src, re.M)
        if m:
            found[name] = int(m[1])
    return hashlib.sha256(raw).hexdigest()[:12], found


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def methods(raw: str) -> dict:
    """The methods text for this folder, from what its result files record; also saved as
    RESULTS/methods.txt."""
    folder = clean_path(raw)
    books = plate_books(folder)
    if not books:
        raise Problem("There are no finished results in this folder yet. Analyze its movies first.")
    sha, consts = template_constants()
    det = {k: set() for k in ("cellpose_model", "img", "diameter_px", "diameter_um", "cellprob_threshold", "flow_threshold")}
    got = {k: set() for k in ("fps", "minutes", "um_per_px", "min_diameter_um", "neuropil", "event_sources",
                              "threshold_std", "sttc_window", "sttc_min_events", "coactivity_window", "boot",
                              "f0_percentile", "c_model", "c_rate", "c_input", "template")}
    px_from_file, resampled, dark, family = True, False, [], set()
    for rid, book in sorted(books.items()):
        plane0 = book.parent
        try:
            t = book_tables(book)
        except Exception as exc:
            raise Problem(f"The workbook of {rid} could not be read ({exc}). Is it open in Excel?")
        S, add = t["summary"], lambda key, v: got[key].add(v) if v is not None else None
        add("fps", _num(S.get(("Recording", "fps"))))
        add("minutes", _num(S.get(("Recording", "duration_min"))))
        for key, name in (("neuropil", "neuropil_coeff"), ("threshold_std", "threshold_std"),
                          ("sttc_window", "sttc_window_sec"), ("sttc_min_events", "sttc_min_events_per_cell"),
                          ("coactivity_window", "coactivity_window_sec")):
            add(key, _num(S.get(("Parameters", name))))
        add("boot", _num(S.get(("Synchrony - STTC (PRIMARY, event-gated)", "STTC_gated_bootstrap_reps"))))
        src = S.get(("Events", "event_signal_source"))
        add("event_sources", str(src) if src else None)
        add("template", str(t["prov"].get("template_sha256_12") or ""))
        family.add(str(t["prov"].get("cascade_family") or ""))
        d = _json(plane0 / "detection_settings.json")
        for k in det:
            if d.get(k) is not None:
                det[k].add(d[k])
        rule = _json(plane0 / "cell_rule.json")
        add("min_diameter_um", rule.get("min_diameter_um"))
        add("um_per_px", rule.get("um_per_px") or d.get("um_per_px"))
        if rule and "TIF" not in str((rule.get("calibration") or {}).get("source", "TIF")):
            px_from_file = False
        casc = _json(plane0 / "cascade_meta.json")
        if casc and "CASCADE" in str(src):
            add("c_model", casc.get("model")); add("c_rate", casc.get("model_rate_hz"))
            add("c_input", casc.get("input_fps")); add("f0_percentile", casc.get("f0_percentile"))
            resampled = resampled or bool(casc.get("resampled"))
        n = int(_json(plane0 / "frame_trim.json").get("n_trimmed") or 0)
        if n:
            dark.append(n)
    same_program = got["template"] == {sha}
    if not same_program:
        consts = {}
    if not got["f0_percentile"] and consts.get("baseline_percentile"):
        got["f0_percentile"].add(consts["baseline_percentile"])
    in_wells = [r for r in books if WELL_RE.match(r)]
    wells = sorted({WELL_RE.match(r)[1] + WELL_RE.match(r)[2] for r in in_wells})
    per_well = sorted({sum(1 for r in in_wells if r.startswith(w)) for w in wells})
    key = {"GC8s": "jgcamp8s", "GC8f": "jgcamp8f"}.get(next(iter(family - {""}), "")) if len(family - {""}) == 1 \
        else None                                   # the firing model says which sensor it was read as
    clump = _clump_read(folder)
    comparison = None
    try:
        res = compare_info(str(folder)).get("result")
        if res:
            comparison = {"names": res["names"], "counts": res["counts"], "only": res.get("only"),
                          "left_out": res.get("excluded") or {}}
    except Problem:
        pass
    facts = {"version": ".".join(version().split(".")[:3]),          # a built app adds the build time as a fourth part
             "n_rec": len(books), "n_wells": len(wells) or None, "per_well": per_well,
             "fps": got["fps"], "minutes": got["minutes"], "um_per_px": got["um_per_px"],
             "trimmed_s": trim_start.trimmed_seconds(folder),
             "dark_frames": len(dark), "dark_max": max(dark) if dark else 0,
             "det": det if any(det.values()) else None, "min_diameter_um": got["min_diameter_um"],
             "px_from_file": px_from_file, "neuropil": got["neuropil"], "f0_percentile": got["f0_percentile"],
             "short": any(m < 2 for m in got["minutes"]), "event_sources": got["event_sources"],
             "cascade": {"model": got["c_model"], "rate": got["c_rate"], "input_fps": got["c_input"],
                         "resampled": resampled} if got["c_model"] else None,
             "threshold_std": got["threshold_std"], "sttc_window": got["sttc_window"],
             "sttc_min_events": got["sttc_min_events"], "boot": got["boot"],
             "coactivity_window": got["coactivity_window"], "consts": consts,
             "versions": {"suite2p": env_version("suite2p", "suite2p"), "cellpose": env_version("suite2p", "cellpose")},
             "clumping": {"version": clump.get("version"), "settings": clump["settings"]}
             if clump and clump.get("settings") else None,
             "min_active": MIN_ACTIVE, "comparison": comparison,
             "sensor": next((s["name"] for s in SENSORS if s["key"] == key), None)}
    out = methods_text.compose(facts)
    if not same_program:
        out["notes"].append("These movies were analyzed with another version of the program than the one "
                            "installed now, so a few fixed counts (how many surrogates) are left out of the "
                            "text. Analyze the folder again to have them written in.")
    path = folder / "RESULTS" / "methods.txt"
    path.parent.mkdir(exist_ok=True)
    made = time.strftime("%Y-%m-%d %H:%M")
    path.write_text(f"Methods text for {folder.name}, written by CaDence on {made}.\n"
                    "Read it against what you did: the program only knows what its own files record.\n"
                    "The Suite2p and Cellpose versions named are the ones installed on this computer today.\n\n"
                    + out["text"] + "\n\nTo add by hand\n" + "\n".join("- " + x for x in out["fill"])
                    + ("\n\nWorth knowing\n" + "\n".join("- " + x for x in out["notes"]) if out["notes"] else "")
                    + "\n", encoding="utf-8")
    return {**out, "file": str(path), "made": made, "folder": str(folder)}


# ── How many plates would it take? ──────────────────────────────────────────
def plan_info() -> dict:
    """What a plan can start from: comparisons across plates, and comparisons on one plate."""
    plates = [{"id": r["folder"], "title": r.get("title"), "made": r.get("made"), "groups": r.get("groups"),
               "plates": r.get("plates"), "only": r.get("only")} for r in paired_saved("plates")]
    wells = []
    for f in known_folders():
        s = plate_summary(f) if f.is_dir() else None
        if not s or s["kind"] != "wells":
            continue
        for res in load_map(f, "wells")["results"].values():
            if res and Path(res.get("workbook", "")).is_file() and len(res.get("names") or []) >= 2:
                wells.append({"id": res["workbook"], "name": s["name"], "names": res["names"][:2],
                              "counts": res["counts"][:2], "made": res.get("made"), "by": res.get("by"),
                              "only": res.get("only"), "example": s["example"]})
    return {"plates": plates, "wells": wells, "alpha": planning.ALPHA, "power": planning.POWER,
            "most": planning.MOST, "fewest": planning.FEWEST, "curve_to": planning.CURVE_TO}


def plan(kind: str, source=None, aims=None, own=None) -> dict:
    """How many plates (kind "plates"), or wells in each group on one plate ("wells"), would
    give a good chance of finding each measure's difference. `aims` gives, per measure, the
    smallest difference worth finding, in place of the one seen. "own": typed numbers."""
    import numpy as np
    aims = {str(k): abs(v) for k, v in ((k, _num(v)) for k, v in (aims or {}).items()) if v}
    rows, notes = [], []
    if kind == "own":
        own = own or {}
        design = "wells" if own.get("design") == "wells" else "plates"
        diff, sd = _num(own.get("diff")), _num(own.get("sd"))
        if not diff or not sd or sd <= 0:
            raise Problem("Type a difference and a spread, both above zero.")
        r = planning.plan(abs(diff), sd, 10 ** 6, design)       # typed numbers are taken as given
        r.update(cautious=None, sd_upper=None)
        return {"kind": "own", "design": design, "title": "Your own numbers", "a": None, "b": None,
                "rows": [{"measure": "Your numbers", "title": "Your numbers", "pct": False, "have": None,
                          "headline": True, **r}], "notes": notes}
    path = clean_path(source or "")
    if kind == "plates":
        if path.resolve().parent != paired_root().resolve() or not (path / "result.json").is_file():
            raise Problem("That comparison is not there any more. Make it again under \"Compare across plates\".")
        res = json.loads((path / "result.json").read_text(encoding="utf-8"))
        a, b = res["groups"][:2]
        for row in [*res.get("headline", []), *res.get("more", [])]:
            pr = next((x for x in row.get("pairs", []) if x["a"] == a and x["b"] == b), None)
            if not pr or not pr.get("n"):
                continue
            r = planning.plan(pr.get("diff"), pr.get("sd"), pr["n"] - 1, "plates", aims.get(row["measure"]))
            rows.append({"measure": row["measure"], "pct": row.get("pct", False), "have": pr["n"],
                         "mean_a": pr.get("mean_a"), "mean_b": pr.get("mean_b"), **r})
        n = max((r["have"] for r in rows), default=0)
        if n == 2:
            notes.append("This comparison has two plates, so the spread between plates rests on a single pair "
                         "of numbers. Treat every count here as a very rough guide.")
        title = res.get("title") or path.name
    elif kind == "wells":
        import figures
        if path.suffix.lower() != ".xlsx" or not path.is_file() or not allowed(path):
            raise Problem("That comparison is not there any more. Make it again under \"Compare my groups\".")
        try:
            table = figures.read_key_numbers(path)
        except Exception as exc:
            raise Problem(f"The comparison file could not be read ({exc}). Is it open in Excel?")
        names = list(table["groups"])
        if len(names) < 2:
            raise Problem("That comparison has fewer than two groups.")
        a, b = names[:2]
        for row in table["rows"]:
            va = [v for w in table["groups"][a] if (v := row["values"].get(w)) is not None]
            vb = [v for w in table["groups"][b] if (v := row["values"].get(w)) is not None]
            if not va or not vb:
                continue
            sd, df = planning.pooled_sd(va, vb)
            r = planning.plan(float(np.mean(vb) - np.mean(va)), sd, df, "wells", aims.get(row["measure"]))
            rows.append({"measure": row["measure"], "pct": row["pct"], "have": min(len(va), len(vb)),
                         "mean_a": float(np.mean(va)), "mean_b": float(np.mean(vb)), **r})
        notes.append("This plans wells on ONE plate. Wells on a plate share the same cells and the same day, "
                     "so more wells make this plate's answer firmer; they do not show that it repeats. "
                     "For that, plan plates.")
        title = path.stem.replace("_plate_comparison", "")
    else:
        raise Problem("Choose what to plan from.")
    for r in rows:
        words = next((w for start, w in PAIRED_HEADLINES if r["measure"].startswith(start)), None)
        r.update(title=words or r["measure"], headline=words is not None)
    order = [start for start, _ in PAIRED_HEADLINES]
    rows.sort(key=lambda r: (not r["headline"], next((i for i, s in enumerate(order) if r["measure"].startswith(s)), 99)))
    return {"kind": kind, "design": kind, "title": title, "a": a, "b": b, "rows": rows, "notes": notes,
            "source": str(path)}


def _slide_source(raw: str) -> Path:
    src = clean_path(raw)
    if src.suffix.lower() not in (".xlsx", ".json") or not src.is_file() or not allowed(src):
        raise Problem("That comparison is not there any more. Compare again first.")
    return src


def slide_list(source: str) -> dict:
    """The graphs of one comparison that can be made into slide pictures."""
    import figures
    src = _slide_source(source)
    try:
        figs = figures.load_figures(src)
    except Exception as exc:
        raise Problem(f"The graphs of this comparison could not be read: {exc}")
    heads = [h for h, _ in PAIRED_HEADLINES]
    return {"source": str(src), "folder": str(src.parent / "slides"),
            "graphs": [{"n": i, "title": f["title"],
                        "headline": any(f["title"].startswith(h) for h in heads)}
                       for i, f in enumerate(figs, 1)]}


def add_pptx_part() -> bool:
    """Installs made before version 0.2 lack the package that writes PowerPoint files. It is
    small, so the app adds it to its own Python the first time it is needed."""
    import figures
    r = run_tool([env_python("analysis"), "-m", "pip", "install", "--no-input",
                  "--disable-pip-version-check", f"python-pptx=={figures.PPTX_PIN}"], timeout=600)
    return r.returncode == 0


def slides(source: str, picks, per_slide=1, transparent=False, heading="", pptx=False, paper=False) -> dict:
    """Slide pictures of the chosen graphs; optionally a PowerPoint file of them, and every
    graph on its own as PDF and SVG for papers and posters."""
    src = _slide_source(source)
    picks = [int(x) for x in picks or []]
    if not picks:
        raise Problem("Tick at least one graph.")
    out = src.parent / "slides"
    argv = [env_python("analysis"), REPO / "tools" / "figures.py", src, "--out", out,
            "--pick", ",".join(str(i) for i in picks), "--per-slide", str(int(per_slide) if per_slide else 1)]
    if transparent:
        argv.append("--transparent")
    if str(heading or "").strip():
        argv += ["--heading", str(heading).strip()[:90]]
    if pptx:
        argv.append("--pptx")
    if paper:
        argv += ["--paper", src.parent / "figures for papers"]

    def run():
        r = run_tool(argv, timeout=900)
        line = next((ln for ln in reversed(r.stdout.splitlines()) if ln.startswith("SLIDES_JSON ")), "")
        if r.returncode != 0 or not line:
            text = r.stdout + r.stderr
            if "PermissionError" in text:
                raise Problem("One of the files is open in another program (PowerPoint?). Close it and save again.")
            raise Problem("The slide pictures could not be made:\n" + text[-1200:])
        return json.loads(line[len("SLIDES_JSON "):])
    res = run()
    if pptx and res.get("pptx_missing"):
        res = run() if add_pptx_part() else res
        if res.get("pptx_missing"):
            res["pptx_problem"] = ("The pictures are saved, but the PowerPoint file could not be made: the part "
                                   "that writes it is missing and could not be downloaded. Connect to the "
                                   "internet and save again.")
    return res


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
    roots = [*known_folders(), install_dir(), paired_root()]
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

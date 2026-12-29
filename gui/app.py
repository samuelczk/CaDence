"""CaDence — GUI.

A thin Streamlit front-end. It does NOT re-implement any analysis:

A newcomer sees two choices:

  * "Analyze my movies" runs tools/analyze_folder.py (all three stages over a
    folder of TIFs) as a background process and shows its progress.
  * "Compare my groups" runs tools/compare_plate.py on an analyzed folder (wells
    grouped by column, row or one by one; quarters of a well are pooled).

"Show advanced tools" adds the modes that start from existing Suite2p output (they
collect what config.json needs, write it, run pipeline/run_pipeline.py, stream its
log, and show the friendly "Key Numbers") and a comparison of hand-picked workbooks.

With the one-click install (install/), the "CaDence" Desktop launcher
starts this with CNP_CONDA_BASE set, and every stage runs in its own environment
of that install. Otherwise launch it with gui/run_gui.sh or gui/run_gui.bat.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import streamlit as st

# ── Paths ──────────────────────────────────────────────────────────────────
GUI_DIR = Path(__file__).resolve().parent
REPO_ROOT = GUI_DIR.parent                      # CaDence/
SETTINGS_PATH = GUI_DIR / "settings.local.json"  # remembers how to run (git-ignored)

# Make the `pipeline` package importable (raw_rate reader, run_group comparison).
import sys as _sys
if str(REPO_ROOT) not in _sys.path:
    _sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "tools") not in _sys.path:
    _sys.path.insert(0, str(REPO_ROOT / "tools"))
import detection_profiles  # noqa: E402
try:
    from pipeline.raw_rate import rate_from_raw
except Exception:  # keep the GUI usable even if the optional reader can't import
    def rate_from_raw(_folder):
        return None, "raw-rate reader unavailable (could not import pipeline.raw_rate)"

# ── Indicator → route table (mirrors config.example.json / config.py) ──────
# The user picks an indicator in plain language; we derive the route slug so
# nobody has to know "cascade_gc8s". This is the single source of that mapping
# for the GUI and is kept in step with pipeline/config.py ROUTE_FAMILY.
INDICATORS = [
    {
        "label": "jGCaMP8s  (genetic sensor, slower)",
        "short": "SRS9 · jGCaMP8s",
        "indicator": "SRS9 jGCaMP8s",
        "route": "cascade_gc8s",
        "note": "CASCADE GC8s model. Your acquisition rate is resampled to the model rate automatically.",
    },
    {
        "label": "jGCaMP8f  (genetic sensor, fast)",
        "short": "SRS10 · jGCaMP8f",
        "indicator": "SRS10 jGCaMP8f",
        "route": "cascade_gc8f",
        "note": "CASCADE GC8f model. Do not downsample the fast indicator — acquire high and let CASCADE resample.",
    },
    {
        "label": "Fluo-4 AM  (dye)",
        "short": "Fluo-4 · dye",
        "indicator": "Fluo-4 AM",
        "route": "dff",
        "note": "CASCADE is GCaMP-only, so dye recordings use ΔF/F₀ event detection. Legacy path, retired going forward.",
    },
]


def make_config(indicator_idx: int, fps: float, neuropil: float) -> dict:
    """Build the config.json dict for a recording (single source of the schema)."""
    sel = INDICATORS[indicator_idx]
    return {
        "_comment": "Written by the CaDence GUI.",
        "indicator": sel["indicator"],
        "native_fps": float(fps),
        "route": sel["route"],
        "neuropil_coeff": float(neuropil),
    }


def guess_indicator_idx(path) -> int:
    """Best-guess indicator from the folder path, using the lab's naming conventions.

    Falls back to SRS9 (index 0). The user can always override per recording.
    """
    s = str(path).lower()
    if "fluo" in s:
        return 2
    if any(k in s for k in ("srs10", "ss10", "jgcamp8f", "gc8f", "8f")):
        return 1
    if any(k in s for k in ("srs9", "ss9", "jgcamp8s", "gc8s", "8s")):
        return 0
    return 0


_SKIP_DIRS = {"__pycache__", ".git", "miniforge3", "anaconda3", "envs",
              "Pretrained_models", "node_modules"}


def find_recordings(parent, max_results: int = 500) -> list:
    """Every recording folder (one holding suite2p/plane0/F.npy) beneath `parent`."""
    parent = Path(parent)
    found, seen = [], set()
    for root, dirs, files in os.walk(parent):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS]
        rp = Path(root)
        if rp.name == "plane0" and rp.parent.name == "suite2p" and "F.npy" in files:
            rec = rp.parent.parent
            if rec not in seen:
                seen.add(rec)
                found.append(rec)
                if len(found) >= max_results:
                    break
    return sorted(found)


# ── Settings persistence ───────────────────────────────────────────────────
def load_settings() -> dict:
    if SETTINGS_PATH.is_file():
        try:
            return json.loads(SETTINGS_PATH.read_text())
        except Exception:
            pass
    return {}


def save_settings(s: dict) -> None:
    try:
        SETTINGS_PATH.write_text(json.dumps(s, indent=2))
    except Exception as exc:  # non-fatal: settings are a convenience
        st.warning(f"Could not save settings: {exc}")


# ── Environment discovery ──────────────────────────────────────────────────
def list_conda_envs() -> list[str]:
    """Named conda environments, best-effort ([] if conda is unavailable)."""
    if not shutil.which("conda"):
        return []
    try:
        out = subprocess.run(
            ["conda", "env", "list", "--json"],
            capture_output=True, text=True, timeout=20, check=True,
        )
        envs = json.loads(out.stdout).get("envs", [])
        names = [Path(p).name for p in envs if Path(p).name and Path(p).name != "anaconda3"]
        # Drop the base prefix (its Path.name is the anaconda folder, already filtered).
        return sorted(set(names))
    except Exception:
        return []


def docker_available() -> bool:
    return shutil.which("docker") is not None


def _prefer(names: list[str], *wants: str) -> str | None:
    for w in wants:
        for n in names:
            if w.lower() in n.lower():
                return n
    return names[0] if names else None


# ── Recording folder validation ────────────────────────────────────────────
def normalize_path(raw: str) -> Path | None:
    raw = (raw or "").strip().strip('"').strip("'")
    if not raw:
        return None
    return Path(os.path.expanduser(raw)).resolve()


def validate_recording(folder: Path) -> tuple[Path, bool, list[str]]:
    """Return (plane0, ok, missing_files). ok means it's a usable plane0 folder."""
    plane0 = folder / "suite2p" / "plane0"
    required = ["F.npy", "Fneu.npy", "iscell.npy", "ops.npy"]
    missing = [f for f in required if not (plane0 / f).is_file()]
    return plane0, (plane0.is_dir() and not missing), missing


def read_ops_hint(plane0: Path) -> dict:
    """Best-effort fs / n-frames from ops.npy (skipped silently if numpy absent)."""
    try:
        import numpy as np
        ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
        return {"fs": ops.get("fs"), "nframes": ops.get("nframes")}
    except Exception:
        return {}


_PICKER = r"""
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
path = filedialog.askdirectory(title=sys.argv[1])
root.destroy()
sys.stdout.write(path or "")
"""


def pick_folder_dialog(title: str = "Select a folder") -> str | None:
    """Native OS folder picker (works when the GUI runs on the same machine).

    Runs in its own small process: Streamlit executes this script on a worker
    thread, and macOS only allows windows on a program's main thread (an in-process
    Tk dialog hangs there).
    """
    try:
        r = subprocess.run([_sys.executable, "-c", _PICKER, title],
                           capture_output=True, text=True, timeout=600)
        return r.stdout.strip() or None
    except Exception:
        return None


# ── The one-click install ──────────────────────────────────────────────────
def installed_base() -> Path | None:
    """The install's conda folder when launched from the Desktop launcher, else None."""
    raw = os.environ.get("CNP_CONDA_BASE")
    if raw and (Path(raw) / "envs").is_dir():
        return Path(raw)
    return None


def installed_python(name: str) -> Path:
    base = installed_base()
    if os.name == "nt":
        return base / "envs" / name / "python.exe"
    return base / "envs" / name / "bin" / "python"


# ── Command construction ───────────────────────────────────────────────────
def build_command(settings: dict, data_dir: Path) -> tuple[list[str], dict, str | None, str]:
    """Return (argv, env, cwd, human_readable). Mirrors docker/run.sh / run_pipeline."""
    env = os.environ.copy()
    mode = settings.get("mode", "conda")

    if mode == "installed":
        env["PIPELINE_CASCADE_PYTHON"] = str(installed_python("cascade"))
        env.pop("PIPELINE_CASCADE_ENV", None)
        env["PYTHONUTF8"] = "1"
        argv = [str(installed_python("analysis")), "-m", "pipeline.run_pipeline", str(data_dir)]
        return argv, env, str(REPO_ROOT), " ".join(argv)

    if mode == "docker":
        image = settings.get("image", "ghcr.io/samuelczk/cadence:latest")
        argv = ["docker", "run", "--rm", "-v", f"{data_dir}:/data", image, "/data"]
        return argv, env, None, " ".join(argv)

    # conda / direct both run the orchestrator from the repo root so
    # `python -m pipeline.run_pipeline` resolves the package.
    if settings.get("cascade_env"):
        env["PIPELINE_CASCADE_ENV"] = settings["cascade_env"]

    if mode == "conda":
        analysis_env = settings.get("analysis_env") or "analysis"
        argv = ["conda", "run", "--no-capture-output", "-n", analysis_env,
                "python", "-m", "pipeline.run_pipeline", str(data_dir)]
    else:  # direct
        py = settings.get("python_path") or "python"
        argv = [py, "-m", "pipeline.run_pipeline", str(data_dir)]

    human = f"PIPELINE_CASCADE_ENV={env.get('PIPELINE_CASCADE_ENV', '')}  " + " ".join(argv)
    return argv, env, str(REPO_ROOT), human


def stream_run(argv, env, cwd, log_box) -> tuple[int, list[str]]:
    """Run the pipeline, streaming stdout/stderr live into log_box. Returns (rc, lines)."""
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env, cwd=cwd,
        )
    except FileNotFoundError as exc:
        log_box.error(f"Could not start the pipeline: {exc}\n\nCommand: {' '.join(argv)}")
        return 127, [str(exc)]

    lines: list[str] = []
    for line in proc.stdout:  # type: ignore[union-attr]
        lines.append(line.rstrip("\n"))
        log_box.code("\n".join(lines[-500:]), language="text")
    proc.wait()
    return proc.returncode, lines


# ── Results rendering ──────────────────────────────────────────────────────
FRIENDLY_SHEETS = ["Key Numbers", "How to Read This",
                   "Firing Rates (per cell)", "Firing Together (per cell)",
                   "Group Events (bursts)", "Teams (assemblies)"]


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


TABLE_CSS = ("<style>"
             ".cnp-table{border-collapse:collapse;width:100%;font-size:0.92rem;margin-bottom:1rem;}"
             ".cnp-table td{border:1px solid rgba(128,128,128,.25);padding:4px 10px;"
             "text-align:left;vertical-align:top;}"
             ".cnp-table tr:first-child td{font-weight:600;}"
             "</style>")


def show_sheet_html(xls, name) -> None:
    """Render one Excel sheet as an HTML table (no pyarrow dependency)."""
    import pandas as pd
    df = pd.read_excel(xls, name, header=None).fillna("")
    table = df.to_html(index=False, header=False, na_rep="", border=0,
                       classes="cnp-table", escape=True)
    st.markdown(TABLE_CSS + table, unsafe_allow_html=True)


def render_results(xlsx_path: Path) -> None:
    import pandas as pd
    try:
        xls = pd.ExcelFile(xlsx_path)
    except Exception as exc:
        st.error(f"Produced a file but could not open it as a workbook: {exc}")
        return

    st.success(f"Done — workbook written to:\n`{xlsx_path}`")
    with open(xlsx_path, "rb") as fh:
        st.download_button("⬇ Download the metrics workbook (.xlsx)", fh,
                           file_name=xlsx_path.name, mime=XLSX_MIME)

    def show_sheet(name: str) -> None:
        show_sheet_html(xls, name)

    if "Key Numbers" in xls.sheet_names:
        st.subheader("Key Numbers")
        show_sheet("Key Numbers")
    if "How to Read This" in xls.sheet_names:
        with st.expander("How to read these numbers"):
            show_sheet("How to Read This")

    other_friendly = [s for s in FRIENDLY_SHEETS
                      if s in xls.sheet_names and s not in ("Key Numbers", "How to Read This")]
    if other_friendly:
        with st.expander("More friendly sheets"):
            tabs = st.tabs(other_friendly)
            for tab, name in zip(tabs, other_friendly):
                with tab:
                    show_sheet(name)

    tech = [s for s in xls.sheet_names if s not in FRIENDLY_SHEETS]
    if tech:
        st.caption("Technical sheets in the workbook: " + ", ".join(tech))


def run_one_recording(folder: Path, config_dict: dict, settings: dict, log_box) -> dict:
    """Write config.json, run the pipeline, stream into log_box. Shared by both modes.

    Returns {rc, xlsx (Path|None), warned (bool), lines}.
    """
    (folder / "config.json").write_text(json.dumps(config_dict, indent=2))
    argv, env, cwd, _ = build_command(settings, folder)
    rc, lines = stream_run(argv, env, cwd, log_box)
    warned = any(("DETECTION settings differ" in ln) or ("may NOT be comparable" in ln)
                 for ln in lines)
    xlsx = None
    if rc == 0:
        wrote = [ln for ln in lines if "[pipeline] wrote " in ln]
        if wrote:
            xlsx = Path(wrote[-1].split("[pipeline] wrote ", 1)[1].strip())
        else:
            xlsx = folder / "suite2p" / "plane0" / f"{folder.name}_metrics.xlsx"
    return {"rc": rc, "xlsx": xlsx, "warned": warned, "lines": lines}


# ── From-microscope-files flow (all three stages, runs in the background) ────
# INDICATORS index -> tools/analyze_folder.py --indicator value
ANALYZE_KEYS = ["jgcamp8s", "jgcamp8f", "fluo4"]
RUN_STATE = "_gui_run.json"     # in <folder>/RESULTS/: which process is analyzing it
RUN_LOG = "_gui_live_log.txt"   # in <folder>/RESULTS/: that process's screen output


def run_alive(state: dict | None) -> bool:
    """Is the analysis recorded in `state` still running?

    Checks that the process is really OUR analysis, not an unrelated program that
    was given the same process number after a restart (Stop must never kill that).
    """
    if not state or not state.get("pid"):
        return False
    pid = int(state["pid"])
    if os.name == "nt":
        # os.kill(pid, 0) would KILL the process on Windows, so ask the OS directly.
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            k32.GetExitCodeProcess(h, ctypes.byref(code))
            if code.value != 259:                      # STILL_ACTIVE
                return False
            # Same process = created when we started it (FILETIME: 100 ns since 1601).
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
    try:   # a finished child of this GUI lingers as a zombie until reaped
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done != 0:
            return False
    except ChildProcessError:
        pass
    r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
    return "analyze_folder.py" in r.stdout


def run_state(folder: Path) -> dict | None:
    p = folder / "RESULTS" / RUN_STATE
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def analyze_argv(folder: Path, ind_idx: int, profile: str, *, dry_run=False, force=False,
                 delete_bin=False, fps=None) -> list[str]:
    argv = [str(installed_python("analysis")), str(REPO_ROOT / "tools" / "analyze_folder.py"),
            str(folder), "--indicator", ANALYZE_KEYS[ind_idx], "--profile", profile]
    if dry_run:
        argv.append("--dry-run")
    if force:
        argv.append("--force")
    if delete_bin:
        argv.append("--delete-bin")
    if fps:
        argv += ["--fps", str(fps)]
    return argv


def start_background(folder: Path, argv: list[str]) -> None:
    """Start the analysis so that it outlives the browser tab AND this GUI's window."""
    results = folder / "RESULTS"
    results.mkdir(exist_ok=True)
    log = open(results / RUN_LOG, "w", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000200 | 0x08000000   # NEW_PROCESS_GROUP | NO_WINDOW
    else:
        kw["start_new_session"] = True
    proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            cwd=str(REPO_ROOT), env=env, **kw)
    (results / RUN_STATE).write_text(json.dumps(
        {"pid": proc.pid, "argv": argv, "t0": time.time(),
         "started": time.strftime("%Y-%m-%d %H:%M")}))


def stop_background(pid: int) -> None:
    """Stop the analysis and everything it started (Suite2p, CASCADE ...)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            import signal
            os.killpg(pid, signal.SIGTERM)
    except Exception:
        pass


def open_in_file_browser(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif _sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:
        st.warning(f"Could not open the folder: {exc}")


def tail(path: Path, n: int = 60) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return ""
    # TensorFlow's progress bars rewrite one line many times; keep only the last copy.
    lines = [ln.split("\r")[-1] for ln in lines]
    return "\n".join(lines[-n:])


def preview_candidates(folder: Path) -> list[Path]:
    """One .tif per recording (the first part of split recordings) for the preview."""
    import re
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in (".tif", ".tiff")
                  and not p.name.startswith("._")
                  and not re.search(r"-file\d+$", p.stem, re.IGNORECASE))


def preview_image(npz_path: str, target_px: float):
    """RGB picture: the detection image in grey, cells outlined in orange, outlines
    below the cell filter in blue, and a cyan reference circle of the chosen cell
    size in the top-left corner."""
    import numpy as np
    d = np.load(npz_path)
    img, lab = d["image"].astype(np.float64), d["labels"]
    below = d["below"] if "below" in d.files else np.array([], int)
    lo, hi = np.percentile(img, [1, 99.5])
    g = np.clip((img - lo) / max(hi - lo, 1e-9), 0, 1)
    rgb = (np.stack([g, g, g], axis=-1) * 255).astype(np.uint8)
    edge = np.zeros(lab.shape, bool)
    for ax in (0, 1):
        for sh in (1, -1):
            edge |= (lab != np.roll(lab, sh, axis=ax)) & (lab > 0)
    rgb[edge] = (255, 140, 0)
    if below.size:
        rgb[edge & np.isin(lab, below)] = (60, 120, 255)
    r = max(1.0, target_px / 2)
    cy = cx = int(r) + 6
    yy, xx = np.ogrid[:lab.shape[0], :lab.shape[1]]
    ring = np.abs(np.hypot(yy - cy, xx - cx) - r) < 0.7
    rgb[ring] = (0, 220, 255)
    scale = max(1, 768 // max(lab.shape))
    if scale > 1:
        rgb = rgb.repeat(scale, axis=0).repeat(scale, axis=1)
    return rgb


PREVIEW_AREAS = {
    "small": "Small centre area (256 × 256 pixels)",
    "quarter": "Centre quarter (512 × 512 pixels)",
    "whole": "Whole image",
}


def preview_time(area: str) -> str:
    if _sys.platform == "darwin":
        return {"small": "about 20 seconds", "quarter": "under a minute",
                "whole": "1-2 minutes"}[area]
    return {"small": "about 3 minutes", "quarter": "about 10 minutes",
            "whole": "about 40 minutes"}[area]


def _draft_profile() -> dict:
    ss = st.session_state
    return {"name": ss.get("pe_name", ""), "cell_size": ss.get("pe_size"),
            "cell_size_unit": ss.get("pe_unit"), "cellprob_threshold": ss.get("pe_cellprob"),
            "flow_threshold": ss.get("pe_flow"), "image": ss.get("pe_img"),
            "min_cell_diameter_um": ss.get("pe_mincell"),
            "um_per_px": ss.get("pe_umpx") or None,
            "notes": ss.get("pe_notes", "")}


# Button callbacks run before the page is redrawn, the only moment Streamlit lets
# them change which profile the selectbox shows.
def _save_profile_cb(overwrite: bool) -> None:
    draft = _draft_profile()
    try:
        detection_profiles.save(draft, overwrite=overwrite)
    except ValueError as e:
        st.session_state["pe_error"] = str(e)
        return
    st.session_state["tif_profile"] = draft["name"].strip()
    st.session_state["pe_loaded"] = None          # refill the editor from what was saved


def _delete_profile_cb(prof: dict) -> None:
    try:
        detection_profiles.delete(prof)
    except (ValueError, OSError) as e:
        st.session_state["pe_error"] = str(e)
        return
    st.session_state["tif_profile"] = detection_profiles.DEFAULT_NAME
    st.session_state.pop("pe_del_sure", None)


def detection_ui(folder: Path) -> dict | None:
    """Step 3: choose (and optionally create, edit and preview) a detection profile."""
    st.subheader("3 · Which objective did you film with?")
    st.caption("This sets how big a cell looks. Use the same choice for a whole experiment, and "
               "never compare 10X with 20X. Other cells or another microscope? Make your own "
               "setting once, just below.")
    profiles = detection_profiles.load_all()
    names = [p["name"] for p in profiles]
    if st.session_state.get("tif_profile") not in names:
        st.session_state["tif_profile"] = detection_profiles.DEFAULT_NAME
    chosen = st.selectbox("Cell settings (detection profile)", names, key="tif_profile",
                          format_func=lambda n: n + ("  (built-in)" if next(
                              p for p in profiles if p["name"] == n)["builtin"] else ""))
    prof = next(p for p in profiles if p["name"] == chosen)
    if prof.get("notes"):
        st.caption(prof["notes"])

    with st.expander("✏️ My cells or microscope are different: make my own setting, with a preview"):
        # Re-fill the editor whenever another profile is chosen.
        if st.session_state.get("pe_loaded") != chosen:
            st.session_state.update({
                "pe_loaded": chosen,
                "pe_name": "" if prof["builtin"] else prof["name"],
                "pe_size": float(prof["cell_size"]),
                "pe_unit": prof["cell_size_unit"],
                "pe_cellprob": float(prof["cellprob_threshold"]),
                "pe_flow": float(prof["flow_threshold"]),
                "pe_img": prof["image"],
                "pe_mincell": float(prof["min_cell_diameter_um"]),
                "pe_umpx": float(prof["um_per_px"] or 0.0),
                "pe_notes": "" if prof["builtin"] else prof.get("notes", ""),
            })
            # (A shown preview stays; it is flagged if the settings no longer match it.)
        st.caption(f"The setting chosen above: {detection_profiles.describe(prof)}.")
        st.markdown("**1. Adjust the settings** (they start from the one chosen above)")
        c1, c2 = st.columns([2, 1])
        with c2:
            unit = st.radio("Cell size in", ["um", "px"], key="pe_unit", horizontal=True,
                            format_func=lambda u: "micrometres" if u == "um" else "pixels")
        with c1:
            size = st.number_input(
                "Cell size: typical diameter of one cell body", key="pe_size",
                min_value=2.0, max_value=300.0, step=0.5,
                help="The most important setting. In micrometres, the program converts it "
                     "to pixels for each file, using the pixel size the microscope stored "
                     "in it (MetaMorph TIFs). Use pixels if your files do not record it.")
        cellprob = st.slider(
            "Cell-probability threshold", min_value=-6.0, max_value=6.0, step=0.5,
            key="pe_cellprob",
            help="Lower = more cells, including faint ones (but also more false ones). "
                 "Higher = fewer, clearer cells. 0 is Cellpose's standard value.")
        flow = st.slider(
            "Shape threshold", min_value=0.0, max_value=3.0, step=0.1, key="pe_flow",
            help="Higher = keeps more irregularly shaped objects. Lower = stricter, only "
                 "well-formed cell shapes. 0.4 is Cellpose's standard value.")
        img = st.radio("Find cells in", list(detection_profiles.IMAGES), key="pe_img",
                       format_func=lambda k: detection_profiles.IMAGES[k])
        f1, f2 = st.columns(2)
        with f1:
            mincell = st.number_input(
                "Smallest cell (micrometres across)", key="pe_mincell",
                min_value=0.0, max_value=100.0, step=0.5,
                help="Outlines smaller than this are not counted as cells (debris, "
                     "fragments, out-of-focus specks). Measured as the diameter of a circle "
                     "with the outline's area. 8 suits iNeurons; 0 counts every outline. "
                     "Suite2p's own cell classifier is not used.")
        with f2:
            umpx = st.number_input(
                "Pixel size (µm per pixel) — only if your files lack it", key="pe_umpx",
                min_value=0.0, max_value=50.0, step=0.01, format="%.4f",
                help="Needed to measure cells in micrometres. MetaMorph TIFs store it and "
                     "it is then always taken from the file. Leave at 0 unless the analysis "
                     "says your files do not record it; then enter the value for your "
                     "objective and camera (from the microscope software or a stage "
                     "micrometer).")

        st.markdown("**2. Preview** on one recording, then adjust and preview again")
        cands = preview_candidates(folder)
        if not cands:
            st.info("No .tif files in this folder to preview on.")
        else:
            pc1, pc2 = st.columns([3, 2])
            with pc1:
                rec = st.selectbox("Recording", cands, format_func=lambda p: p.name, key="pe_rec")
            with pc2:
                area = st.selectbox("Area", list(PREVIEW_AREAS), key="pe_area",
                                    index=2 if _sys.platform == "darwin" else 0,
                                    format_func=lambda a: f"{PREVIEW_AREAS[a]} — {preview_time(a)}")
            if st.button("🔍 Preview cell detection"):
                import tempfile
                out = str(Path(tempfile.gettempdir()) / f"cnp_preview_{os.getpid()}.npz")
                argv = [str(installed_python("suite2p")),
                        str(REPO_ROOT / "tools" / "preview_detection.py"), str(rec),
                        "--out", out, "--area", area,
                        "--diameter-um" if unit == "um" else "--diameter", str(size),
                        "--cellprob-threshold", str(cellprob), "--flow-threshold", str(flow),
                        "--img", img, "--min-cell-um", str(mincell)]
                if umpx:
                    argv += ["--um-per-px", str(umpx)]
                fps_override = st.session_state.get("tif_fps_override")
                if fps_override:
                    argv += ["--fps", str(fps_override)]
                with st.spinner(f"Finding cells ({preview_time(area)})…"):
                    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
                if r.returncode == 0 and Path(out).is_file():
                    st.session_state["pe_preview"] = {
                        "npz": out, "summary": json.loads(r.stdout.strip().splitlines()[-1]),
                        "settings": (size, unit, cellprob, flow, img, mincell, umpx,
                                     str(rec), area)}
                else:
                    st.session_state.pop("pe_preview", None)
                    st.error("The preview did not work:\n\n" + (r.stdout + r.stderr)[-1500:])
            pv = st.session_state.get("pe_preview")
            if pv:
                sm = pv["summary"]
                stale = pv["settings"] != (size, unit, cellprob, flow, img, mincell, umpx,
                                           str(rec), area)
                st.image(preview_image(pv["npz"], sm["diameter_px"]), width="stretch",
                         caption=("Orange = cells. Blue = outlines smaller than the "
                                  "smallest-cell size, which are not counted. Cyan circle (top "
                                  "left) = the cell size you entered. Grey = the image cells "
                                  "are found in."))
                conv = (f" ({sm['diameter_px'] * sm['um_per_px']:.1f} µm)" if sm.get("um_per_px")
                        else "")
                n_out = sm.get("n_outlined", sm["n_cells"])
                if sm.get("filter_applied", False):
                    counted = (f"**{sm['n_cells']} cells** in this area ({n_out} outlined, "
                               f"{sm['n_below_filter']} smaller than {sm['min_cell_um']:g} µm). ")
                else:
                    counted = (f"**{n_out} objects outlined** in this area. ")
                st.markdown(
                    counted + f"Cell size used: "
                    f"{sm['diameter_px']:.1f} pixels{conv}; the outlined objects are typically "
                    f"{(sm['median_cell_px'] or 0):.1f} pixels across.")
                if not sm.get("filter_applied", True):
                    st.warning("This file does not record its pixel size, so the smallest-cell "
                               "filter cannot be shown, and the full analysis will stop at this "
                               "recording. Enter the pixel size above.")
                st.caption("A preview, not the final result: it skips motion correction and uses "
                           f"the first {sm['frames_used']} frames. The full analysis then removes "
                           "some objects (overlapping, too small or too large), so it reports "
                           "somewhat fewer cells.  \n**Reading it:** outlines much smaller or "
                           "larger than the cells → change the cell size. Faint cells missed → "
                           "lower the cell-probability threshold. Outlines on background or "
                           "debris → raise it.")
                if stale:
                    st.warning("The settings changed since this preview. Preview again to see them.")

        st.markdown("**3. Save** the settings as a profile, so every analysis can use them")
        st.text_input("Profile name", key="pe_name",
                      placeholder="e.g. Smith lab, HEK-iNeurons, 20X")
        st.text_area("Notes (cell line, microscope, objective…)", key="pe_notes", height=80)
        own = (not prof["builtin"]) and st.session_state["pe_name"].strip() == prof["name"]
        b1, b2, b3 = st.columns(3)
        b1.button("💾 Save as a new profile", on_click=_save_profile_cb, args=(False,))
        b2.button("💾 Save changes to this profile", disabled=not own,
                  on_click=_save_profile_cb, args=(True,),
                  help="Only for your own profiles, keeping the same name.")
        if not prof["builtin"]:
            sure = b3.checkbox("Yes, delete it", key="pe_del_sure")
            b3.button("🗑 Delete this profile", disabled=not sure,
                      on_click=_delete_profile_cb, args=(prof,))
        if st.session_state.get("pe_error"):
            st.error(st.session_state.pop("pe_error"))
        if prof["builtin"]:
            st.caption("Built-in profiles cannot be changed. To change the settings, give "
                       "them a name and save them as a new profile.")
    return prof


def example_folder() -> Path:
    """Where the example movies go: inside the install, so uninstalling removes them."""
    return installed_base().parent / "example plate"


def _use_example_cb() -> None:
    try:
        from make_example_movies import make_example
        st.session_state["tif_folder"] = str(make_example(example_folder()))
        st.session_state["tif_profile"] = detection_profiles.DEFAULT_NAME
    except Exception as exc:
        st.session_state["example_error"] = str(exc)


def folder_hints_indicator(folder: Path) -> bool:
    """True when the folder's name says which sensor was used (else the user must choose)."""
    low = str(folder).lower()
    return any(k in low for k in ("fluo", "jgcamp8", "gc8s", "gc8f", "srs9", "srs10"))


CHECK_ROW = re.compile(r"^  (\S+)\s+(\d+) frames\s+(?:([\d.]+)s|\?)\s+"
                       r"(?:([\d.]+) Hz \(.*?\)|NO RATE\b.*?--fps)\s+"
                       r"(SKIP \(done\)|REDO \(.*?\)|run)")


def parse_check(text: str) -> list[dict]:
    """The rows of `batch_suite2p --dry-run`: one dict per recording."""
    out = []
    for ln in text.splitlines():
        m = CHECK_ROW.match(ln)
        if m:
            out.append({"id": m[1], "frames": int(m[2]), "sec": float(m[3]) if m[3] else None,
                        "fps": float(m[4]) if m[4] else None, "todo": m[5]})
    return out


def hours_text(minutes: float) -> str:
    if minutes < 55:
        return f"about {max(5, round(minutes / 5) * 5)} minutes"
    return f"about {minutes / 60:.0f} hour{'s' if minutes >= 90 else ''}"


def check_summary(rows: list[dict]) -> None:
    """What the check found, in words and one small table."""
    todo = [r for r in rows if not r["todo"].startswith("SKIP")]
    mins_each = 5.5 if _sys.platform == "darwin" else 45      # 3-min, 1024 x 1024 movies
    if not todo:
        st.success("Every movie in this folder is already analyzed. The results are below.")
    else:
        txt = f"**{len(todo)} movie{'s' if len(todo) != 1 else ''} ready to analyze.**"
        if sum(r["frames"] for r in todo) / len(todo) >= 1000:
            txt += f" Expect {hours_text(len(todo) * mins_each)}."
        st.success(txt)
    words = {"run": "will be analyzed", "SKIP (done)": "already done, will be skipped"}
    cells = "".join(
        f"<tr><td>{html.escape(r['id'])}</td>"
        f"<td>{'?' if r['sec'] is None else f'{r_len(r)}'}</td>"
        f"<td>{'unknown' if r['fps'] is None else f'{r_fps(r)}'}</td>"
        f"<td>{html.escape(words.get(r['todo'], 'will be analyzed again (new cell settings)'))}</td></tr>"
        for r in rows)
    st.markdown(TABLE_CSS + "<table class='cnp-table'><tr><td>Recording</td><td>Length</td>"
                "<td>Frame rate</td><td>What will happen</td></tr>" + cells + "</table>",
                unsafe_allow_html=True)


def r_len(r: dict) -> str:
    return f"{r['sec'] / 60:.1f} min" if r["sec"] >= 60 else f"{r['sec']:.0f} s"


def r_fps(r: dict) -> str:
    return f"{r['fps']:.3g} per second"


def tif_ui(settings: dict) -> None:
    if installed_base() is None:
        st.warning("This page needs the one-click install (see HOW_TO_INSTALL.md) and must be "
                   "started from the **CaDence** launcher on the Desktop. "
                   "Without it, run Suite2p yourself and use the advanced tools below.")
        return

    if "tif_folder" not in st.session_state and st.session_state.get("last_folder"):
        st.session_state["tif_folder"] = st.session_state["last_folder"]
    st.subheader("1 · Pick the folder with your movies")
    st.caption("The folder that holds the `.tif` files themselves, for example one plate.")
    c1, c2 = st.columns([4, 1])
    with c2:        # drawn first: a widget's value can only be set before it is drawn
        if st.button("Browse…", key="tif_browse", width="stretch"):
            picked = pick_folder_dialog("Select the folder that contains the .tif movies")
            if picked:
                st.session_state["tif_folder"] = picked
    with c1:
        folder_str = st.text_input("Folder of TIFs", key="tif_folder",
                                   label_visibility="collapsed",
                                   placeholder="Click Browse, or paste a folder here")
    folder = normalize_path(folder_str)
    if not folder:
        with st.container(border=True):
            st.markdown("**First time here?** Try it on six tiny pretend movies. The program "
                        "makes them on this computer in a few seconds.")
            st.button("🧪 Use the example movies", on_click=_use_example_cb)
        if st.session_state.get("example_error"):
            st.error("Could not make the example movies: " + st.session_state.pop("example_error"))
        return
    if not folder.is_dir():
        st.error(f"Not a folder: {folder}")
        return
    st.session_state["last_folder"] = str(folder)
    is_example = folder == example_folder().resolve()
    if st.session_state.get("tif_ind_for") != str(folder):   # another folder: ask again
        st.session_state["tif_ind_for"] = str(folder)
        st.session_state.pop("tif_ind", None)
        if is_example:
            st.session_state["tif_ind"] = 0
        elif folder_hints_indicator(folder):
            st.session_state["tif_ind"] = guess_indicator_idx(folder)
    if is_example:
        st.info("**These are pretend movies with a known answer.** In row B the cells flash "
                "together; in row C each cell flashes on its own. Leave the choices below as "
                "they are, check, start, then compare row B with row C.")

    # An analysis already running (or finished) on this folder takes over the page.
    state = run_state(folder)
    if run_alive(state):
        progress_panel(folder, state)
        return
    if state:
        finished_banner(folder)
        show_results_folder(folder)
        st.divider()
        st.markdown("#### Run this folder again")

    n_tif = sum(1 for p in folder.iterdir() if p.is_file()
                and p.suffix.lower() in (".tif", ".tiff") and not p.name.startswith("._"))
    n_done = sum(1 for _ in folder.glob("*/suite2p/plane0/F.npy"))
    if n_tif == 0 and n_done == 0:
        st.error("There are no `.tif` files directly inside this folder. Pick the folder that "
                 "holds the movies themselves, not a folder above it.")
        return
    st.success(f"Found {n_tif} `.tif` file{'s' if n_tif != 1 else ''}"
               + (f" · {n_done} recording{'s' if n_done != 1 else ''} already processed" if n_done else ""))

    st.subheader("2 · Which calcium sensor did you use?")
    labels = [i["label"] for i in INDICATORS]
    ind_idx = st.radio("Sensor", range(len(labels)), format_func=lambda i: labels[i],
                       index=None, key="tif_ind", label_visibility="collapsed")
    if ind_idx is None:
        st.caption("Choose one to go on. It matters: each sensor is read with its own model.")
        show_results_folder(folder) if not state else None
        return

    prof = detection_ui(folder)

    with st.expander("Options (most people can skip this)"):
        delete_bin = st.checkbox(
            "Delete Suite2p's large temporary file (data.bin) after each recording",
            value=True,
            help="Each recording's data.bin is 0.6-2 GB. It is only needed to re-run cell "
                 "detection inside the Suite2p program, so deleting it is safe for this "
                 "analysis and saves a lot of disk space.")
        force = st.checkbox("Redo recordings that were already analyzed", value=False)
        fps_override = st.number_input(
            "Frames per second (Hz). ONLY if the check says the frame rate is unknown",
            min_value=0.0, max_value=1000.0, value=0.0, step=1.0,
            help="Normally the frame rate is read from each file's own timestamps "
                 "(MetaMorph/MetaSeries TIFs). TIFs from other software may not carry "
                 "them; then type the acquisition rate here. It applies to every file "
                 "in the folder. Leave at 0 otherwise.") or None
        st.session_state["tif_fps_override"] = fps_override

    st.subheader("4 · Check, then start")
    # A check counts only for exactly what it checked.
    check_key = json.dumps([str(folder), ind_idx, prof["name"], fps_override, force])
    if st.button("🔍 Check my movies"):
        with st.spinner("Reading the files… (nothing is changed)"):
            r = subprocess.run(analyze_argv(folder, ind_idx, prof["name"], dry_run=True,
                                            force=force, fps=fps_override),
                               capture_output=True, text=True, cwd=str(REPO_ROOT),
                               encoding="utf-8", errors="replace",
                               env={**os.environ, "PYTHONUTF8": "1"})
        st.session_state["tif_check"] = {"folder": str(folder), "key": check_key,
                                         "rc": r.returncode, "out": r.stdout + r.stderr}
    chk = st.session_state.get("tif_check")
    checked_ok = bool(chk and chk.get("key") == check_key and chk["rc"] == 0)
    if chk and chk["folder"] == str(folder) and chk.get("key") != check_key:
        st.info("You changed a choice above since the last check. Check again.")
    elif chk and chk["folder"] == str(folder):
        rows = parse_check(chk["out"])
        if chk["rc"] == 0:
            if rows:
                check_summary(rows)
            else:
                st.success("The check found no problem.")
            if any(r["todo"].startswith("REDO") for r in rows):
                st.warning("Some recordings were analyzed before with **different cell "
                           "settings**. They will be analyzed again, and their earlier "
                           "results replaced.")
            slow = [r["id"] for r in rows if r["fps"] and r["fps"] < 15]
            if ANALYZE_KEYS[ind_idx] == "jgcamp8f" and slow:
                st.warning(f"**jGCaMP8f is a fast sensor, but {len(slow)} of these movies have "
                           "fewer than 15 frames per second.** Its firing model misses most "
                           "activity at that speed. Choose **Fluo-4** in step 2 instead: that "
                           "counts flashes directly and does not use the model.")
        elif "NO RATE" in chk["out"]:
            st.error("These files do not say how fast they were filmed. Open **Options** above, "
                     "type the frames per second, and check again.")
        else:
            st.error("The check found a problem. Fix it before starting:")
        with st.expander("Details of the check", expanded=chk["rc"] != 0):
            st.code(chk["out"][-6000:], language="text")

    if not checked_ok:
        st.caption("The Start button switches on after the check.")
    if st.button("▶ Start the analysis", type="primary", disabled=not checked_ok):
        start_background(folder, analyze_argv(folder, ind_idx, prof["name"], force=force,
                                              delete_bin=delete_bin, fps=fps_override))
        st.rerun()
    st.caption("It runs in the background, so you can close this browser tab and come back later. "
               "Keep the computer on and plugged in, and keep a laptop's lid open. "
               + ("A 3-minute movie takes about 5-6 minutes on a Mac."
                  if _sys.platform == "darwin" else
                  "A 3-minute movie takes roughly 45 minutes on a Windows PC, so start big "
                  "folders before a weekend."))
    if not state:
        show_results_folder(folder)


def show_results_folder(folder: Path) -> None:
    results = folder / "RESULTS"
    wbs = sorted(results.glob("*_metrics.xlsx")) if results.is_dir() else []
    if not wbs:
        return
    st.divider()
    st.subheader(f"Your results ({len(wbs)} recording{'s' if len(wbs) != 1 else ''})")
    st.caption("One Excel workbook per recording, in a new folder called RESULTS inside your "
               "movie folder. Start with the sheet called Key Numbers.")
    b1, b2 = st.columns(2)
    if b1.button("📂 Open the RESULTS folder", width="stretch"):
        open_in_file_browser(results)
    b2.button("📊 Next: compare my groups", width="stretch", type="primary",
              on_click=_go_compare_cb, args=(str(folder),))
    pick = st.selectbox("Show the Key Numbers of", [w.name for w in wbs], key="tif_show")
    if pick:
        render_results(results / pick)


def run_progress(log: str) -> tuple[float, str] | None:
    """(fraction done, words) from the run's own headings, or None before the first one."""
    s2 = re.findall(r"^# STAGES 2-3 \[(\d+)/(\d+)\] (\S+)", log, re.M)
    if s2:
        i, n, rid = s2[-1]
        return 0.8 + 0.2 * (int(i) - 1) / int(n), f"Step 2 of 2: measuring activity · {rid} ({i} of {n})"
    s1 = re.findall(r"^\[(\d+)/(\d+)\] (\S+)", log, re.M)
    if s1:
        # After a freeze stage 1 starts again and numbers only the movies still to do
        # ("[1/2]" where it said "[2/3]"); the ones no longer listed are done, so count
        # against the largest total seen (same rule as the app's engine.stage1_place).
        last_i, last_n, rid = s1[-1]
        n = max(int(x) for _i, x, _r in s1)
        i = n - int(last_n) + int(last_i)
        return 0.8 * (i - 1) / n, f"Step 1 of 2: finding the cells · {rid} ({i} of {n})"
    return None


def progress_panel(folder: Path, state: dict) -> None:
    st.info(f"⏳ **Working on this folder** (started {state.get('started', '?')}). "
            "You can close this browser tab; it keeps going.")
    if st.button("■ Stop the analysis"):
        stop_background(state["pid"])
        st.warning("Stopped. Starting again later continues where it left off.")
        time.sleep(1)
        st.rerun()

    @st.fragment(run_every=5)
    def live():
        s = run_state(folder)
        if not run_alive(s):
            st.rerun()   # finished: redraw the whole page with the results
        prog = run_progress(tail(folder / "RESULTS" / RUN_LOG, 100000))
        if prog:
            st.progress(prog[0], text=prog[1])
        with st.expander("Details (what the program is printing)"):
            st.code(tail(folder / "RESULTS" / RUN_LOG), language="text")
    live()


def finished_banner(folder: Path) -> None:
    """After a background run has ended, say how it went."""
    log = tail(folder / "RESULTS" / RUN_LOG, 400)
    summary = log[log.rfind("SUMMARY"):] if "SUMMARY" in log else log[-2500:]
    m = re.search(r"(\d+)/(\d+) recordings analysed", log)
    if m and m[1] == m[2]:
        st.success(f"**Finished.** All {m[2]} recordings were analyzed." if m[2] != "1"
                   else "**Finished.** The recording was analyzed.")
    elif m:
        st.warning(f"**Finished, but only {m[1]} of {m[2]} recordings worked.** The list below "
                   "says which ones failed and why. Often it is a view with no cells in it.")
    else:
        st.error("**The last analysis of this folder stopped before the end.** Start it again to "
                 "continue where it left off. Its last lines:")
    with st.expander("Details of the run", expanded=not (m and m[1] == m[2])):
        st.code(summary, language="text")


# ── Page ───────────────────────────────────────────────────────────────────
st.set_page_config(page_title="CaDence", page_icon="🧠", layout="centered")
settings = load_settings()

st.title("🧠 CaDence")
st.caption("Turns calcium movies of neurons into numbers: how many cells fire, how often, and "
           "how much they fire together.")

if installed_base() is not None:
    # One-click install: every stage has its own environment in a known place.
    settings["mode"] = "installed"
else:
    if settings.get("mode") == "installed":   # saved by an installed copy; not usable here
        settings.pop("mode")
    # --- Execution settings (set once, remembered) -----------------------------
    with st.expander("⚙️ How to run the pipeline (set this once)", expanded=not SETTINGS_PATH.is_file()):
        envs = list_conda_envs()
        have_docker = docker_available()

        mode_options = []
        if envs:
            mode_options.append("conda")
        if have_docker:
            mode_options.append("docker")
        mode_options.append("direct")
        default_mode = settings.get("mode") or mode_options[0]
        if default_mode not in mode_options:
            mode_options.insert(0, default_mode)

        mode = st.radio(
            "Execution mode",
            mode_options,
            index=mode_options.index(default_mode),
            help=("conda: run in your named conda envs (recommended for the manual install).  "
                  "docker: use the bundled image (needs Docker Desktop).  "
                  "direct: one Python that has everything including TensorFlow."),
            horizontal=True,
        )
        settings["mode"] = mode

        if mode == "conda":
            if envs:
                a_default = settings.get("analysis_env") or _prefer(envs, "analysis", "cascade")
                c_default = settings.get("cascade_env") or _prefer(envs, "cascade")
                settings["analysis_env"] = st.selectbox(
                    "Analysis env (runs metrics + orchestration)",
                    envs, index=envs.index(a_default) if a_default in envs else 0)
                settings["cascade_env"] = st.selectbox(
                    "CASCADE env (stage 2, needs TensorFlow)",
                    envs, index=envs.index(c_default) if c_default in envs else 0)
            else:
                st.info("No conda envs detected. Switch to 'direct' or 'docker'.")
        elif mode == "docker":
            settings["image"] = st.text_input(
                "Docker image",
                settings.get("image", "ghcr.io/samuelczk/cadence:latest"))
        else:  # direct
            settings["python_path"] = st.text_input(
                "Python interpreter (must import numpy/scipy/pandas + TensorFlow for CASCADE)",
                settings.get("python_path", "python"))
            if envs:
                c_default = settings.get("cascade_env") or _prefer(envs, "cascade")
                use_sep = st.checkbox("CASCADE (stage 2) lives in a separate conda env",
                                      value=bool(settings.get("cascade_env")))
                settings["cascade_env"] = (
                    st.selectbox("CASCADE env", envs, index=envs.index(c_default) if c_default in envs else 0)
                    if use_sep else None)

        if st.button("💾 Save these settings"):
            save_settings(settings)
            st.success("Saved.")

st.divider()


# ── Single-recording flow ──────────────────────────────────────────────────
def single_recording_ui(settings: dict) -> None:
    # --- Step 1: recording folder ---
    st.subheader("1 · Pick the recording folder")
    st.caption("The folder that **contains** `suite2p/` (not the plane0 folder itself). "
               "`config.json` will be written here.")

    col_a, col_b = st.columns([4, 1])
    with col_a:
        folder_str = st.text_input("Recording folder path",
                                   value=st.session_state.get("folder_str", ""),
                                   label_visibility="collapsed",
                                   placeholder="/path/to/2026.06.10/…_002")
    with col_b:
        if st.button("Browse…", width="stretch"):
            picked = pick_folder_dialog()
            if picked:
                st.session_state["folder_str"] = picked
                st.rerun()

    folder = normalize_path(folder_str)
    plane0 = None
    ok = False
    if folder:
        if not folder.is_dir():
            st.error(f"Not a folder: {folder}")
        else:
            plane0, ok, missing = validate_recording(folder)
            if ok:
                hint = read_ops_hint(plane0)
                msg = f"✅ Found Suite2p output: `{plane0}`"
                if hint.get("nframes"):
                    msg += f"  · {hint['nframes']} frames"
                st.success(msg)
            else:
                st.error(f"`{plane0}` is missing: {', '.join(missing)}. "
                         "Point me at the folder that contains `suite2p/plane0/` with the Suite2p `.npy` files.")

    # --- Step 2: describe the recording ---
    st.subheader("2 · Describe the recording")
    labels = [i["label"] for i in INDICATORS]
    sel_idx = st.radio("Indicator", range(len(labels)),
                       format_func=lambda i: labels[i], index=0)
    sel = INDICATORS[sel_idx]
    st.caption(sel["note"])

    ops_fs = read_ops_hint(plane0).get("fs") if (plane0 and ok) else None
    default_fps = round(float(ops_fs), 3) if ops_fs else 45.0

    # Keep the rate in session_state so the "Read from raw file" button can set it.
    # Re-seed the default whenever the selected folder changes.
    folder_key = str(folder) if folder else ""
    if st.session_state.get("single_fps_folder") != folder_key:
        st.session_state["single_fps_folder"] = folder_key
        st.session_state["single_fps"] = default_fps
        st.session_state.pop("single_fps_src", None)

    c_fps, c_btn = st.columns([3, 2])
    with c_fps:
        fps = st.number_input(
            "Acquisition frame rate (Hz) — this recording's true rate",
            min_value=0.1, max_value=1000.0, step=1.0, key="single_fps",
            help="The recording's true rate. Suite2p's stored fs is unreliable — use "
                 "'Read from raw file' to get it from the movie's own timestamps.")
    def _read_rate_cb(rec_folder):
        # runs as an on_click callback -> before the widget re-instantiates, so
        # writing the 'single_fps' key here is allowed (unlike inside the run body).
        rate, src = rate_from_raw(rec_folder)
        if rate:
            st.session_state["single_fps"] = round(float(rate), 3)
            st.session_state["single_fps_src"] = f"✅ read {rate:.2f} Hz from {src}"
        else:
            st.session_state["single_fps_src"] = f"ℹ️ {src}"

    with c_btn:
        st.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)  # align with input
        st.button("📷 Read from raw file", disabled=not (folder and ok),
                  width="stretch", on_click=_read_rate_cb, args=(folder,))

    src_msg = st.session_state.get("single_fps_src")
    if src_msg:
        st.caption(src_msg)
    elif ops_fs:
        st.caption(f"ℹ️ Suite2p's stored fs is {float(ops_fs):.3g} Hz "
                   f"(a hint only — verify against the raw file).")

    with st.expander("Advanced"):
        neuropil = st.number_input("Neuropil coefficient", min_value=0.0, max_value=2.0,
                                   value=float(settings.get("neuropil_coeff", 0.7)), step=0.05)

    config_dict = make_config(sel_idx, fps, neuropil)
    with st.expander("Preview config.json that will be written"):
        st.code(json.dumps(config_dict, indent=2), language="json")

    # --- Step 3: run ---
    st.subheader("3 · Run")
    if folder:
        _, _, _, human = build_command(settings, folder)
        st.caption("Command:")
        st.code(human, language="bash")

    can_run = bool(folder and ok)
    if st.button("▶ Run pipeline", type="primary", disabled=not can_run):
        save_settings({**settings, "neuropil_coeff": float(neuropil)})
        st.info("Running… CASCADE's first run on a new indicator may download a model (one time).")
        log_box = st.empty()
        with st.spinner("Processing — this can take a few minutes on longer recordings."):
            try:
                out = run_one_recording(folder, config_dict, settings, log_box)
            except Exception as exc:
                st.error(f"Could not run: {exc}")
                st.stop()
        if out["warned"]:
            st.warning("⚠️ Suite2p **detection settings differ from canonical** — your numbers may not be "
                       "comparable to the reference runs. See the log for the differing keys.")
        if out["rc"] == 0 and out["xlsx"]:
            st.session_state["last_result"] = str(out["xlsx"])
        else:
            st.error(f"Pipeline exited with code {out['rc']}. See the log above.")
            st.session_state.pop("last_result", None)

    last = st.session_state.get("last_result")
    if last and Path(last).exists():
        st.divider()
        st.subheader("Results")
        render_results(Path(last))


# ── Batch-queue flow ───────────────────────────────────────────────────────
def batch_ui(settings: dict) -> None:
    st.subheader("Batch queue")
    st.caption("Queue several recordings and run them one after another. Each writes its "
               "own `config.json` and its own `*_metrics.xlsx`.")

    st.session_state.setdefault("queue", [])
    st.session_state.setdefault("queue_next_id", 1)

    def add_folder(folder: Path) -> bool:
        existing = {Path(it["folder"]) for it in st.session_state["queue"]}
        if folder in existing:
            return False
        plane0, ok, _ = validate_recording(folder)
        if not ok:
            return False
        qid = st.session_state["queue_next_id"]
        st.session_state["queue_next_id"] += 1
        fs = read_ops_hint(plane0).get("fs")
        st.session_state["queue"].append({
            "id": qid, "folder": str(folder),
            "indicator_idx": guess_indicator_idx(folder),
            "fps": float(fs) if fs else 45.0,
        })
        return True

    # --- add by scanning a parent folder ---
    with st.container(border=True):
        st.markdown("**Scan a parent folder** — finds every recording (a `suite2p/plane0`) beneath it.")
        c1, c2 = st.columns([4, 1])
        with c1:
            parent_str = st.text_input("Parent folder", key="batch_parent",
                                       label_visibility="collapsed",
                                       placeholder="/path/to/2026.06.10")
        with c2:
            if st.button("Browse…", key="batch_browse", width="stretch"):
                picked = pick_folder_dialog()
                if picked:
                    st.session_state["batch_parent"] = picked
                    st.rerun()
        if st.button("🔍 Scan & add", disabled=not parent_str):
            parent = normalize_path(parent_str)
            if not parent or not parent.is_dir():
                st.error("Not a folder.")
            else:
                with st.spinner("Scanning…"):
                    recs = find_recordings(parent)
                if not recs:
                    st.warning("No `suite2p/plane0` folders found under there.")
                else:
                    added = sum(1 for r in recs if add_folder(r))
                    st.success(f"Found {len(recs)} recording(s); added {added} new.")
                    st.rerun()

    # --- add one folder ---
    with st.container(border=True):
        st.markdown("**Add one folder**")
        c1, c2 = st.columns([4, 1])
        with c1:
            one_str = st.text_input("Recording folder", key="batch_one",
                                     label_visibility="collapsed",
                                     placeholder="/path/to/…_002")
        with c2:
            if st.button("➕ Add", key="batch_add_one", width="stretch", disabled=not one_str):
                folder = normalize_path(one_str)
                if folder and add_folder(folder):
                    st.session_state["batch_one"] = ""
                    st.rerun()
                else:
                    st.error("Not added — not a valid Suite2p folder, or already queued.")

    queue = st.session_state["queue"]
    if not queue:
        st.info("Queue is empty. Add recordings above.")
        return

    with st.expander("Advanced (applies to every queued recording)"):
        batch_neuropil = st.number_input("Neuropil coefficient", 0.0, 2.0,
                                         value=float(settings.get("neuropil_coeff", 0.7)),
                                         step=0.05, key="batch_neuropil")

    st.markdown(f"**Queue — {len(queue)} recording(s)**  ·  edit indicator / rate per row")
    hdr = st.columns([3, 3, 1.6, 0.7])
    hdr[0].caption("Recording"); hdr[1].caption("Indicator")
    hdr[2].caption("Rate (Hz)"); hdr[3].caption(" ")

    results = st.session_state.get("batch_results", {})
    remove_id = None
    for it in queue:
        qid = it["id"]
        folder = Path(it["folder"])
        c = st.columns([3, 3, 1.6, 0.7])
        with c[0]:
            st.write(f"`{folder.name}`")
            st.caption(str(folder.parent))
            r = results.get(str(qid))
            if r:
                st.write(r["badge"])
        with c[1]:
            st.selectbox("indicator", range(len(INDICATORS)), index=it["indicator_idx"],
                         format_func=lambda i: INDICATORS[i]["short"],
                         key=f"q_ind_{qid}", label_visibility="collapsed")
        with c[2]:
            st.number_input("fps", 0.1, 1000.0, value=float(it["fps"]), step=1.0,
                            key=f"q_fps_{qid}", label_visibility="collapsed")
        with c[3]:
            if st.button("🗑", key=f"q_rm_{qid}", help="Remove from queue"):
                remove_id = qid
    if remove_id is not None:
        st.session_state["queue"] = [it for it in queue if it["id"] != remove_id]
        st.rerun()

    b = st.columns([1, 1, 3])
    if b[0].button("Clear queue"):
        st.session_state["queue"] = []
        st.session_state.pop("batch_results", None)
        st.rerun()
    run_all = b[1].button(f"▶ Run all ({len(queue)})", type="primary")

    if run_all:
        save_settings({**settings, "neuropil_coeff": float(batch_neuropil)})
        results = {}
        total = len(queue)
        prog = st.progress(0.0, text="Starting…")
        for n, it in enumerate(queue, 1):
            qid = it["id"]
            folder = Path(it["folder"])
            idx = int(st.session_state.get(f"q_ind_{qid}", it["indicator_idx"]))
            fps = float(st.session_state.get(f"q_fps_{qid}", it["fps"]))
            prog.progress((n - 1) / total, text=f"[{n}/{total}] {folder.name} — running…")
            with st.expander(f"[{n}/{total}] {folder.name}", expanded=True):
                log_box = st.empty()
                try:
                    out = run_one_recording(folder, make_config(idx, fps, batch_neuropil),
                                            settings, log_box)
                except Exception as exc:
                    results[str(qid)] = {"ok": False, "badge": f"❌ error: {exc}", "xlsx": None}
                    continue
                if out["rc"] == 0 and out["xlsx"] and out["xlsx"].exists():
                    badge = "✅ done" + ("  ·  ⚠️ detection differs" if out["warned"] else "")
                    results[str(qid)] = {"ok": True, "badge": badge, "xlsx": str(out["xlsx"])}
                else:
                    results[str(qid)] = {"ok": False, "badge": f"❌ exit code {out['rc']}", "xlsx": None}
        prog.progress(1.0, text="Batch complete.")
        st.session_state["batch_results"] = results

    # --- summary (persists across reruns, e.g. download clicks) ---
    results = st.session_state.get("batch_results", {})
    shown = {str(it["id"]): it for it in queue}
    results = {k: v for k, v in results.items() if k in shown}
    if results:
        st.divider()
        ok_n = sum(1 for r in results.values() if r["ok"])
        st.subheader(f"Batch results — {ok_n}/{len(results)} succeeded")
        for it in queue:
            r = results.get(str(it["id"]))
            if not r:
                continue
            folder = Path(it["folder"])
            cols = st.columns([4, 2])
            cols[0].write(f"`{folder.name}` — {r['badge']}")
            if r["ok"] and r["xlsx"] and Path(r["xlsx"]).exists():
                with open(r["xlsx"], "rb") as fh:
                    cols[1].download_button(
                        "⬇ .xlsx", fh, file_name=Path(r["xlsx"]).name, key=f"dl_{it['id']}",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── Compare my groups (one analyzed folder) ─────────────────────────────────
WELL_RE = re.compile(r"^([A-H])([0-9]{2})(?:_s[0-9]+)?$")
GROUP_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#b98900"]     # as in compare_plate.py
LAYOUTS = {"col": "Each column is one group", "row": "Each row is one group",
           "well": "Some other way (I will set each well)"}
HEADLINE_GRAPHS = [("Percent_active", "How many cells fired"),
                   ("Average_firing_rate", "How often they fired"),
                   ("and_how_big_vs_chance", "How much they fired together (above chance)"),
                   ("Network_bursts", "How often the whole network fired at once")]


def _go_compare_cb(folder: str) -> None:
    st.session_state["page"] = "groups"
    st.session_state["cmpg_folder"] = folder


def _go_analyze_cb(folder: str) -> None:
    st.session_state["page"] = "movies"
    st.session_state["last_folder"] = folder
    st.session_state.pop("tif_folder", None)


def plate_books(folder: Path) -> dict:
    """{recording: workbook} for an analyzed folder; the same rule as compare_plate.py."""
    books = {}
    for wb in sorted(folder.glob("*/suite2p/plane0/*_metrics.xlsx")):
        rid = wb.parent.parent.parent.name
        if wb.name in (f"{folder.name}_{rid}_metrics.xlsx", f"{rid}_metrics.xlsx"):
            books[rid] = wb
    return books


def tidy_groups(typed: dict) -> dict:
    """{unit: typed name} -> {group: [units]}. Blank = left out; 'wt' and 'WT ' are one group."""
    groups, seen = {}, {}
    for unit, name in typed.items():
        name = " ".join(str(name or "").replace("=", " ").split())
        if name:
            groups.setdefault(seen.setdefault(name.casefold(), name), []).append(unit)
    return groups


def in_units(well: str, units: list) -> bool:
    return well in units or well[0] in units or well[1:] in units


def plate_map_html(wells: list, groups: dict) -> str:
    """The plate as a small coloured grid, so a typing mistake is easy to see."""
    rows, cols = sorted({w[0] for w in wells}), sorted({w[1:] for w in wells})
    colour = {g: GROUP_COLOURS[i % len(GROUP_COLOURS)] for i, g in enumerate(groups)}
    out = ["<table class='cnp-table' style='width:auto'><tr><td></td>",
           *(f"<td style='text-align:center'>{c}</td>" for c in cols), "</tr>"]
    for r in rows:
        out.append(f"<tr><td><b>{r}</b></td>")
        for c in cols:
            g = next((g for g, u in groups.items() if in_units(r + c, u)), None)
            if r + c not in wells:
                out.append("<td style='opacity:.35;text-align:center'>·</td>")
            elif g is None:
                out.append("<td style='opacity:.6;text-align:center'>left out</td>")
            else:
                out.append(f"<td style='background:{colour[g]};color:#fff;text-align:center;"
                           f"font-weight:600'>{html.escape(g)}</td>")
        out.append("</tr>")
    return TABLE_CSS + "".join(out) + "</table>"


def analysis_python(settings: dict) -> list | None:
    """How to start Python in the environment that has the metrics packages."""
    if installed_base() is not None:
        return [str(installed_python("analysis"))]
    if settings.get("mode", "conda") == "conda" and shutil.which("conda"):
        return ["conda", "run", "--no-capture-output", "-n",
                settings.get("analysis_env") or "analysis", "python"]
    if settings.get("mode") == "direct":
        return [settings.get("python_path") or "python"]
    return None


def comparison_warnings(books: list) -> list:
    """Reasons these recordings should not be compared with each other."""
    from pipeline.run_group import detection_of, read_summary
    out, dets, srcs = [], {}, set()
    for p in books:
        label, sig = detection_of(p)
        if sig is not None:
            dets.setdefault(sig, label)
        srcs.add(str(read_summary(p).get(("Events", "event_signal_source"))))
    if len(dets) > 1:
        out.append("These recordings were analyzed with **different cell settings** ("
                   + ", ".join(sorted(dets.values())) + "), which find different cells. "
                   "Analyze them all again with one setting before comparing.")
    if len(srcs - {"None"}) > 1:
        out.append("These recordings do not all measure firing the same way ("
                   + ", ".join(sorted(srcs - {"None"})) + "), so their numbers cannot be "
                   "compared. Were they filmed with different sensors?")
    return out


def groups_ui(settings: dict) -> None:
    st.subheader("1 · Pick a folder you have already analyzed")
    if "cmpg_folder" not in st.session_state and st.session_state.get("last_folder"):
        st.session_state["cmpg_folder"] = st.session_state["last_folder"]
    c1, c2 = st.columns([4, 1])
    with c2:
        if st.button("Browse…", key="cmpg_browse", width="stretch"):
            picked = pick_folder_dialog("Select the folder you analyzed")
            if picked:
                st.session_state["cmpg_folder"] = picked
    with c1:
        folder = normalize_path(st.text_input("Analyzed folder", key="cmpg_folder",
                                              label_visibility="collapsed",
                                              placeholder="Click Browse, or paste a folder here"))
    if not folder:
        st.caption("The same folder you picked under **Analyze my movies**.")
        return
    if not folder.is_dir():
        st.error(f"Not a folder: {folder}")
        return
    st.session_state["last_folder"] = str(folder)
    books = plate_books(folder)
    if not books and folder.name == "RESULTS":
        st.error("That is the RESULTS folder. Pick the folder it is in.")
        return
    if not books:
        st.error("There are no finished results in this folder yet. Analyze its movies first.")
        st.button("🎬 Analyze this folder", on_click=_go_analyze_cb, args=(str(folder),))
        return
    wells = sorted({m[1] + m[2] for m in map(WELL_RE.match, books) if m},
                   key=lambda w: (w[1:], w[0]))
    if not wells:
        recordings_groups(folder, books)
        return
    in_wells = [r for r in books if WELL_RE.match(r)]
    msg = f"Found {len(wells)} well{'s' if len(wells) != 1 else ''}."
    if len(in_wells) > len(wells):
        msg += (f" They were filmed as {len(in_wells)} recordings (several places per well). "
                "The recordings of a well are combined, so **each well counts once**.")
    st.success(msg)
    others = sorted(set(books) - set(in_wells))
    if others:
        st.caption("Left out, because their names are not wells: " + ", ".join(others))

    st.subheader("2 · Which wells belong to which group?")
    if "cmpg_layout" not in st.session_state and installed_base() is not None \
            and folder == example_folder().resolve():
        st.session_state["cmpg_layout"] = "row"
    layout = st.radio("Layout", list(LAYOUTS), format_func=LAYOUTS.get, index=None,
                      key="cmpg_layout", label_visibility="collapsed")
    if layout is None:
        st.caption("Look at how the plate was planted, and choose the line that fits.")
        return
    units = {"col": sorted({w[1:] for w in wells}), "row": sorted({w[0] for w in wells}),
             "well": wells}[layout]
    word = {"col": "Column", "row": "Row", "well": "Well"}[layout]
    st.caption("Type the group's name in each box, for example WT or KCNT1. Use the same name "
               "for everything in the same group. Leave a box empty to leave it out.")
    typed = {}
    for k in range(0, len(units), 4):
        for col, u in zip(st.columns(4), units[k:k + 4]):
            typed[u] = col.text_input(f"{word} {u}", key=f"cmpg_{layout}_{u}_{folder}")
    groups = tidy_groups(typed)
    if not groups:
        return
    st.markdown("**Is this your plate?**")
    st.markdown(plate_map_html(wells, groups), unsafe_allow_html=True)

    st.subheader("3 · Compare")
    if len(groups) < 2:
        st.caption("Name at least two different groups to compare them.")
        return
    names = list(groups)
    if len(names) > 2:
        st.caption(f"The graphs and the test compare the first two groups, **{names[0]}** and "
                   f"**{names[1]}**. The Excel file lists all {len(names)}.")
    key = json.dumps([str(folder), groups])
    if st.button("📊 Compare my groups", type="primary", key="cmpg_run"):
        py = analysis_python(settings)
        if py is None:
            st.error("Comparing needs the one-click install, or a conda environment set above.")
            return
        out = folder / "RESULTS" / f"{folder.name}_plate_comparison.xlsx"
        argv = [*py, str(REPO_ROOT / "tools" / "compare_plate.py"), str(folder), "--out", str(out)]
        for g, u in groups.items():
            argv += ["--group", f"{g}={','.join(u)}"]
        with st.spinner("Comparing (up to a minute for a full plate)…"):
            r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
            used = [p for rid, p in books.items() if WELL_RE.match(rid) and any(
                in_units(rid[:3], u) for u in groups.values())]
            st.session_state["cmpg_result"] = {
                "key": key, "rc": r.returncode, "log": (r.stdout + r.stderr)[-3000:],
                "out": str(out), "names": names[:2],
                "n": [sum(in_units(w, groups[g]) for w in wells) for g in names[:2]],
                "warn": comparison_warnings(used) if r.returncode == 0 else []}
    res = st.session_state.get("cmpg_result")
    if not res:
        return
    if res["key"] != key:
        st.info("You changed the groups since the last comparison. Compare again.")
        return
    if res["rc"] != 0:
        if "PermissionError" in res["log"]:
            st.error("The comparison file is open in Excel. Close it and compare again.")
        else:
            st.error("The comparison did not work:")
            st.code(res["log"], language="text")
        return
    show_plate_comparison(res)


def show_plate_comparison(res: dict) -> None:
    out = Path(res["out"])
    for w in res["warn"]:
        st.warning(w)
    (a, b), (na, nb) = res["names"], res["n"]
    st.success(f"**Done.** {a}: {na} well{'s' if na != 1 else ''}. {b}: {nb} well{'s' if nb != 1 else ''}.")
    c1, c2 = st.columns(2)
    if c1.button("📂 Open the folder with the Excel file", width="stretch"):
        open_in_file_browser(out.parent)
    with open(out, "rb") as fh:
        c2.download_button("⬇ Save a copy of the Excel file", fh, file_name=out.name,
                           mime=XLSX_MIME, width="stretch")
    pngs = sorted((out.parent / f"{out.name[:-len('_plate_comparison.xlsx')]}_graphs").glob("[0-9]*.png"))
    shown = [(p, words) for stem, words in HEADLINE_GRAPHS
             for p in pngs[:] if p.stem.split("_", 1)[1].startswith(stem)]
    for k in range(0, len(shown), 2):
        for col, (p, words) in zip(st.columns(2), shown[k:k + 2]):
            col.markdown(f"**{words}**")
            col.image(str(p), width="stretch")
    st.markdown(
        "**How to read a graph.** Each dot is one well. The thick line is the group's average. "
        "The p-value says how easily chance alone could give a difference this big: smaller "
        "means harder to explain by chance, and below 0.05 is the usual cut-off.")
    st.caption("With jGCaMP8, how often cells fired is an estimate: one bright flash can count as "
               "several firings.")
    st.caption("This is one plate. Wells on the same plate share the same cells and the same day, "
               "so repeat it on other plates before you rely on a difference. Many measures are "
               "tested at once, so one small p-value on its own can be luck.")
    rest = [p for p in pngs if p not in [q for q, _ in shown]]
    if rest:
        with st.expander(f"All the other graphs ({len(rest)})"):
            for k in range(0, len(rest), 3):
                for col, p in zip(st.columns(3), rest[k:k + 3]):
                    col.image(str(p), width="stretch")


def recordings_groups(folder: Path, books: dict) -> None:
    """The names are not wells: each recording is one sample, grouped one by one."""
    from pipeline.run_group import GroupError, build_comparison
    st.success(f"Found {len(books)} analyzed recording{'s' if len(books) != 1 else ''}.")
    st.caption("Their names are not plate wells (like B02), so each recording counts as one sample.")
    st.subheader("2 · Which group is each recording in?")
    st.caption("Type the group's name in each box, for example WT or KCNT1. Leave a box empty to "
               "leave that recording out.")
    typed = {}
    for rid in books:
        c = st.columns([3, 2])
        c[0].markdown(f"`{rid}`")
        typed[rid] = c[1].text_input(rid, key=f"cmpg_rec_{rid}_{folder}", label_visibility="collapsed")
    groups = tidy_groups(typed)
    st.subheader("3 · Compare")
    if len(groups) < 2:
        st.caption("Name at least two different groups to compare them.")
        return
    key = json.dumps([str(folder), groups])
    if st.button("📊 Compare my groups", type="primary", key="cmpg_run"):
        out = folder / "RESULTS" / "group_comparison.xlsx"
        out.parent.mkdir(exist_ok=True)
        try:
            build_comparison([{"path": str(books[r]), "group": g, "label": r}
                              for g, rs in groups.items() for r in rs], out)
            st.session_state["cmpg_result"] = {"key": key, "rc": 0, "out": str(out)}
        except PermissionError:
            st.error("The comparison file is open in Excel. Close it and compare again.")
        except GroupError as exc:
            st.error(str(exc))
    res = st.session_state.get("cmpg_result")
    if res and res["key"] == key:
        show_group_workbook(res["out"])


# ── Compare-recordings flow ────────────────────────────────────────────────
def compare_ui(settings: dict) -> None:
    st.subheader("Compare hand-picked workbooks")
    st.caption("Pool several finished `*_metrics.xlsx` into one comparison workbook — "
               "per-group means and a two-group contrast (e.g. WT vs KCNT1). "
               "**You** assign the group labels; genotype isn't read from the files. "
               "For one plate, use **Compare my groups** instead: it also draws graphs. "
               "Quarters of one well (`_s1`, `_s2` …) are combined, so each well counts once.")

    import sys as _sys
    if str(REPO_ROOT) not in _sys.path:
        _sys.path.insert(0, str(REPO_ROOT))
    try:
        from pipeline.run_group import build_comparison, _guess_group, _scan_workbooks, GroupError
    except Exception as exc:
        st.error(f"Could not load the comparison tool: {exc}")
        return

    st.session_state.setdefault("cmp_items", [])
    st.session_state.setdefault("cmp_next_id", 1)

    def add_wb(path: Path) -> bool:
        if path in {Path(it["path"]) for it in st.session_state["cmp_items"]}:
            return False
        cid = st.session_state["cmp_next_id"]
        st.session_state["cmp_next_id"] += 1
        st.session_state["cmp_items"].append(
            {"id": cid, "path": str(path), "group": _guess_group(path)})
        return True

    with st.container(border=True):
        st.markdown("**Scan a folder for finished workbooks** (`*_metrics.xlsx`).")
        c1, c2 = st.columns([4, 1])
        with c1:
            parent = st.text_input("Folder", key="cmp_parent",
                                   label_visibility="collapsed",
                                   placeholder="/path/to/session")
        with c2:
            if st.button("Browse…", key="cmp_browse", width="stretch"):
                p = pick_folder_dialog()
                if p:
                    st.session_state["cmp_parent"] = p
                    st.rerun()
        if st.button("🔍 Scan & add", disabled=not parent):
            par = normalize_path(parent)
            if not par or not par.is_dir():
                st.error("Not a folder.")
            else:
                wbs = _scan_workbooks(par)
                if not wbs:
                    st.warning("No `*_metrics.xlsx` found under there.")
                else:
                    added = sum(1 for w in wbs if add_wb(Path(w)))
                    st.success(f"Found {len(wbs)} workbook(s); added {added} new.")
                    st.rerun()

    with st.container(border=True):
        st.markdown("**Add one workbook**")
        c1, c2 = st.columns([4, 1])
        with c1:
            one = st.text_input("Workbook", key="cmp_one",
                                label_visibility="collapsed",
                                placeholder="/path/to/2169_metrics.xlsx")
        with c2:
            if st.button("➕ Add", key="cmp_add_one", width="stretch", disabled=not one):
                p = normalize_path(one)
                if p and p.is_file() and add_wb(p):
                    st.session_state["cmp_one"] = ""
                    st.rerun()
                else:
                    st.error("Not added — not a file, or already listed.")

    items = st.session_state["cmp_items"]
    if not items:
        st.info("Add some `*_metrics.xlsx` workbooks above.")
        return

    st.markdown(f"**{len(items)} recording(s)**  ·  set a group label per row")
    hdr = st.columns([4, 2, 0.7])
    hdr[0].caption("Workbook"); hdr[1].caption("Group"); hdr[2].caption(" ")
    remove_id = None
    for it in items:
        cid = it["id"]
        p = Path(it["path"])
        c = st.columns([4, 2, 0.7])
        with c[0]:
            st.write(f"`{p.name}`")
            st.caption(str(p.parent))
        with c[1]:
            st.text_input("group", value=it["group"], key=f"cmp_grp_{cid}",
                          label_visibility="collapsed")
        with c[2]:
            if st.button("🗑", key=f"cmp_rm_{cid}", help="Remove"):
                remove_id = cid
    if remove_id is not None:
        st.session_state["cmp_items"] = [x for x in items if x["id"] != remove_id]
        st.rerun()

    default_out = str(Path(items[0]["path"]).parent / "group_comparison.xlsx")
    out_path = st.text_input("Save the comparison workbook to",
                             value=st.session_state.get("cmp_out", default_out), key="cmp_out")

    b = st.columns([1, 1, 3])
    if b[0].button("Clear list"):
        st.session_state["cmp_items"] = []
        st.session_state.pop("cmp_result", None)
        st.rerun()
    if b[1].button("▶ Build comparison", type="primary"):
        built = [{"path": it["path"],
                  "group": st.session_state.get(f"cmp_grp_{it['id']}", it["group"]),
                  "label": None} for it in items]
        try:
            st.session_state["cmp_result"] = build_comparison(built, out_path)
        except GroupError as exc:
            st.error(str(exc))
            st.session_state.pop("cmp_result", None)
        except Exception as exc:
            st.error(f"Failed to build the comparison: {exc}")
            st.session_state.pop("cmp_result", None)

    show_group_workbook(st.session_state.get("cmp_result"))


def show_group_workbook(res) -> None:
    """Show a workbook made by pipeline.run_group."""
    if res and Path(res).exists():
        st.divider()
        st.subheader("Comparison")
        with open(res, "rb") as fh:
            st.download_button("⬇ Download group_comparison.xlsx", fh,
                               file_name=Path(res).name, mime=XLSX_MIME)
        import pandas as pd
        try:
            xls = pd.ExcelFile(res)
        except Exception as exc:
            st.error(f"Built the file but could not reopen it: {exc}")
            return
        try:   # surface the workbook's own warnings (mixed event sources / detection)
            lines = [str(r[0]) for r in xls.parse("How to read", header=None).itertuples(index=False)
                     if isinstance(r[0], str)]
        except Exception:
            lines = []
        i = 0
        while i < len(lines):
            if lines[i].startswith("!! WARNING"):
                block = [lines[i].replace("!! WARNING:", "**Warning:**")]
                i += 1
                while i < len(lines) and lines[i].startswith("   "):
                    block.append(lines[i].strip())
                    i += 1
                st.warning("  \n".join(block))
            else:
                i += 1
        for sheet in ["Contrast", "By group", "Per recording"]:
            if sheet in xls.sheet_names:
                label = "Per recording (all values)" if sheet == "Per recording" else sheet
                with st.expander(label, expanded=(sheet == "Contrast")):
                    show_sheet_html(xls, sheet)
        if "How to read" in xls.sheet_names:
            with st.expander("How to read / caveats"):
                show_sheet_html(xls, "How to read")


# ── Menu ───────────────────────────────────────────────────────────────────
def _go_cb(page: str) -> None:
    st.session_state["page"] = page


ADVANCED = {"one": "One Suite2p recording", "batch": "Batch of Suite2p recordings",
            "books": "Compare hand-picked workbooks"}
page = st.session_state.setdefault("page", "movies")
m1, m2 = st.columns(2)
m1.button("🎬  Analyze my movies", key="nav_movies", width="stretch", on_click=_go_cb,
          args=("movies",), type="primary" if page == "movies" else "secondary")
m2.button("📊  Compare my groups", key="nav_groups", width="stretch", on_click=_go_cb,
          args=("groups",), type="primary" if page == "groups" else "secondary")
st.divider()
if page == "groups":
    groups_ui(settings)
elif page == "one":
    single_recording_ui(settings)
elif page == "batch":
    batch_ui(settings)
elif page == "books":
    compare_ui(settings)
else:
    tif_ui(settings)

st.divider()
if st.toggle("Show advanced tools", key="show_advanced",
             value=installed_base() is None or page in ADVANCED):
    st.caption("The first two start from folders that already hold Suite2p output "
               "(suite2p/plane0). The third pools workbooks from any folders.")
    for col, (key, label) in zip(st.columns(3), ADVANCED.items()):
        col.button(label, key=f"nav_{key}", width="stretch", on_click=_go_cb, args=(key,),
                   type="primary" if page == key else "secondary")

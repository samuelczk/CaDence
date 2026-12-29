#!/usr/bin/env python
"""Stage 1 in bulk: run Suite2p over every TIF in a folder, one recording each.

The GUI in iNeuron-NetSync/gui/ batches stages 2-3 (CASCADE + metrics) but
does NOT run Suite2p. This closes that gap so a whole plate is one command instead of
N passes through the Suite2p GUI.

For each <parent>/<name>.tif it creates <parent>/<ID>/suite2p/plane0/ using the
project's locked detection recipe (Cellpose `cpsam`, img='meanImg', diameter 12) and
the recording's OWN frame rate, read from the TIF's MetaMorph per-frame timestamps --
never the value typed at acquisition. Point the GUI's "Scan a parent folder" at
<parent> afterwards and every recording appears in the batch queue.

Resumable: a recording whose plane0/F.npy already exists is skipped unless --force.

Dark final frames: when acquisition stopped mid-exposure, the last 1-3 frames are dark. New
runs drop them (see find_dark_tail for the exact rule and its guards) by feeding Suite2p a
trimmed copy of the last TIF part, written to the scratch folder and deleted after the run;
the raw TIF is never modified. What was dropped is recorded in plane0/frame_trim.json.
--no-trim turns this off. Detection settings are otherwise unchanged.

Cell selection is NOT Suite2p's classifier any more: run apply_cell_rule.py (stage 1b) on
each plane0 afterwards -- run_plate.sh (lab) and tools/analyze_folder.py
(iNeuron-NetSync) do this automatically.

Several positions per well: when a folder holds <well>_s1, _s2 ... of the same well, each
position is its own recording and output folder (C02_s1, C02_s2 ...). A folder with one
position per well keeps plain well names (C02), as before.

Split recordings: MetaMorph caps a TIF near 2 GB, so a long stream is saved as
<name>.tif + <name>-file002.tif (+ -file003 ...). Those parts are ONE recording. They are
joined in order into a single Suite2p run, after checking from the per-frame timestamps
that each part starts one frame interval after the previous one ends. Run separately,
the parts would share a well ID and the second would overwrite the first.

Usage (run in the suite2p env):
    python batch_suite2p.py "D:\\data\\hSyn jGcAMP8s\\WT"
    python batch_suite2p.py "D:\\data\\WT" --tau 0.25 --diameter 12
    python batch_suite2p.py "D:\\data\\WT" --force          # redo finished ones
    python batch_suite2p.py "D:\\data\\WT" --delete-bin     # reclaim ~630 MB/recording
    python batch_suite2p.py "D:\\data\\WT" --no-trim        # keep dark final frames

Detection settings (defaults = the lab's locked recipe for iNeurons at 10X):
    --diameter 12 (pixels) or --diameter-um 16.4 (converted per recording from the
    TIF's own pixel size), --cellprob-threshold 0, --flow-threshold 0.4, --img meanImg.
A recording already processed with DIFFERENT detection settings is redone; one
processed with the same settings is skipped as before. The settings applied are
written to plane0/detection_settings.json.

Redoing a recording (changed settings, or --force) first moves its old suite2p/
folder aside to suite2p_previous_<time>/ (nothing is deleted). Suite2p must start
from an empty folder: run into an old one, it finds reg_outputs.npy, decides the
movie is "already registered" and skips motion correction, so the redo is not a
fresh run (seen on B05: 336 cells / STTC 0.20 in place vs 337 / 0.28 fresh).

Freezes: now and then the reader hangs for good while it opens the next part of a
split recording (2516 G11 and DEAF1 E10, Dec 2026: 0% CPU, data.bin stops growing
exactly where part 1 ends; the same file goes through on a second try). So the work
runs in a second copy of this script (the "worker") and the first copy only watches
it. When the worker has used no processor time AND its data.bin has not changed for
--freeze-minutes (default 15), the watcher stops it, deletes the half-written
data.bin, moves the rest of that recording's half-made suite2p/ folder aside to
suite2p_frozen_<time>/, and starts the worker again: it redoes that recording and
carries on with the ones after it. A recording that freezes more than
--freeze-retries times (default 2) is left out and reported as FROZEN, and the
others still run. --freeze-minutes 0 turns the watcher off (everything then runs in
one process, as before). The watcher changes nothing about how a recording is
processed; a slow but working run is never stopped, because it uses processor time.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np


def frame_stamps(tif_path):
    """Per-frame MetaMorph timestamps of one TIF: (stamps, n_frames, first-page desc).

    `stamps` is shorter than n_frames (possibly empty) when a page lacks a readable stamp.
    """
    import tifffile

    with tifffile.TiffFile(str(tif_path)) as tf:
        pages = tf.pages
        n = len(pages)
        stamps = []
        for pg in pages:
            tag = pg.tags.get("DateTime")
            if tag is None:
                break
            try:
                stamps.append(datetime.strptime(tag.value, "%Y%m%d %H:%M:%S.%f"))
            except ValueError:
                break
        desc = pages[0].tags.get("ImageDescription")
        return stamps, n, (None if desc is None else str(desc.value))


def read_true_fps(parts):
    """True frame rate of one recording (a list of its TIF parts, in order).

    Suite2p's stored `fs` is whatever was typed at acquisition and is unreliable, so
    the timestamps are the authority. Falls back to the MetaMorph "Exposure: N msec"
    header, then to None (caller must then supply --fps).
    Returns (fps, source, n_frames, problem). `problem` is None, or a sentence saying
    why the parts are not one continuous recording -- the caller must then refuse it.
    """
    per_part = [frame_stamps(t) for t in parts]
    n = sum(p[1] for p in per_part)
    complete = all(len(st) == nf and nf >= 1 for st, nf, _ in per_part)
    stamps = [t for st, _, _ in per_part for t in st] if complete else per_part[0][0]
    fps, src = None, "unknown"
    if len(stamps) >= 3:
        dt = np.diff([(t - stamps[0]).total_seconds() for t in stamps])
        pos = dt[dt > 0]
        if pos.size:
            fps, src = float(1.0 / np.median(pos)), "TIF timestamps"
    if fps is None and per_part[0][2] is not None:
        m = re.search(r"Exposure:\s*([0-9.]+)\s*msec", per_part[0][2])
        if m and float(m.group(1)) > 0:
            fps, src = 1000.0 / float(m.group(1)), "exposure header"

    problem = None
    if len(parts) > 1:
        if not complete:
            problem = "split recording without full timestamps -- cannot prove the parts join"
        elif fps is None:
            problem = "split recording with no readable frame rate"
        else:
            frame = 1.0 / fps
            for (a, _, _), (b, _, _), name in zip(per_part, per_part[1:], parts[1:]):
                gap = (b[0] - a[-1]).total_seconds()
                if not 0.5 * frame <= gap <= 1.5 * frame:
                    problem = (f"{name.name} starts {gap:.3f}s after the previous part ends "
                               f"(one frame = {frame:.3f}s) -- not a continuation")
                    break
    return fps, src, n, problem


PART_RE = re.compile(r"-file(\d+)$", re.IGNORECASE)


def group_parts(tifs):
    """Group MetaMorph split files into recordings: {base stem: [tif parts in order]}.

    <name>.tif is part 1; <name>-file002.tif, -file003 ... follow in number order. Plain
    sorting gets this wrong ('-' sorts before '.', so -file002 would come first).
    """
    groups = {}
    for t in tifs:
        m = PART_RE.search(t.stem)
        base = t.stem[:m.start()] if m else t.stem
        groups.setdefault(base, []).append((int(m.group(1)) if m else 1, t))
    return {b: [t for _, t in sorted(v)] for b, v in sorted(groups.items())}


# --- dark final frames ------------------------------------------------------------------
# When acquisition stops mid-exposure, the last 1-3 frames are partly or wholly dark (seen
# at 0.10-0.36x the preceding level on the 2026-08-25 plate). Every trace then ends in a
# deep dip, which drives every ROI's skew strongly negative. That no longer decides which
# ROIs are cells (apply_cell_rule.py uses size), but it still distorts the traces, so new
# runs drop those frames before Suite2p sees the movie.
#
# The trimmed run is the TRAILING frames darker than DARK_FRAC x the movie's median frame
# brightness -- with two guards, because on this lab's data the 90% rule alone would also
# cut real frames from slowly bleaching recordings (folder 1: 745 of 3221 frames; 2167: 24
# of 100; 2168: 76 of 1000; 20x C04: 7 at 0.89x):
#   * at most MAX_DARK_TAIL frames. A longer dim tail is bleaching or a lighting change,
#     not a truncated exposure; it is reported and left in.
#   * the drop must be ABRUPT: the darkest tail frame must also be below DARK_FRAC x the
#     median of the LOCAL_REF (3) frames immediately before the tail -- a step from one
#     frame to the next, as a cut-off exposure is. A fade fails this even when its last
#     frames dip under 90% of the movie median (a 20-frame reference let a 12-frame fade
#     through in testing, because it mostly measured the plateau before the fade).
# Only the end can be trimmed. Removing frames from the middle would break the time base.
DARK_FRAC = 0.9
MAX_DARK_TAIL = 5
LOCAL_REF = 3
MEDIAN_SAMPLE = 400      # pages sampled evenly across the movie for the median brightness


def len_pages(tif):
    import tifffile

    with tifffile.TiffFile(str(tif)) as tf:
        return len(tf.pages)


def _page_mean(tf, i):
    return float(tf.pages[i].asarray().mean())


def find_dark_tail(parts):
    """How many final frames to drop. Returns (k, info); k == 0 means keep everything.

    Reads only ~MEDIAN_SAMPLE + MAX_DARK_TAIL + LOCAL_REF pages, not the whole movie."""
    import tifffile

    info = dict(rule=f"trailing frames < {DARK_FRAC} x median frame brightness, at most "
                     f"{MAX_DARK_TAIL}, and an abrupt drop vs the {LOCAL_REF} frames before",
                n_trimmed=0, reason="")
    tfs = [tifffile.TiffFile(str(p)) for p in parts]
    try:
        lens = [len(t.pages) for t in tfs]
        total = sum(lens)
        info["n_frames_tif"] = total
        if total < MAX_DARK_TAIL + LOCAL_REF + 10:
            info["reason"] = "movie too short to judge - nothing trimmed"
            return 0, info
        starts = np.cumsum([0] + lens[:-1])

        def mean_at(g):                                   # global frame index -> mean
            j = int(np.searchsorted(starts, g, side="right") - 1)
            return _page_mean(tfs[j], int(g - starts[j]))

        sample = np.unique(np.linspace(0, total - 1, min(MEDIAN_SAMPLE, total)).astype(int))
        med = float(np.median([mean_at(g) for g in sample]))
        info["median_frame_mean"] = round(med, 3)
        if not med > 0:
            info["reason"] = "median frame brightness is not positive - nothing trimmed"
            return 0, info
        tail_idx = list(range(total - 1, total - 1 - (MAX_DARK_TAIL + 1), -1))
        tail = {g: mean_at(g) for g in tail_idx}
        k = 0
        while k <= MAX_DARK_TAIL and tail[total - 1 - k] < DARK_FRAC * med:
            k += 1
        info["last_frames_vs_median"] = [round(tail[g] / med, 3) for g in sorted(tail)][-MAX_DARK_TAIL:]
        if k == 0:
            info["reason"] = "no dark final frame"
            return 0, info
        if k > MAX_DARK_TAIL:
            info["reason"] = (f"more than {MAX_DARK_TAIL} dim final frames - looks like "
                              f"bleaching or a lighting change, not truncation - nothing trimmed")
            return 0, info
        ref = float(np.median([mean_at(g) for g in range(total - k - LOCAL_REF, total - k)]))
        darkest = min(tail[total - 1 - i] for i in range(k))
        info["darkest_vs_local"] = round(darkest / ref, 3) if ref > 0 else None
        if not (ref > 0 and darkest < DARK_FRAC * ref):
            info["reason"] = ("dim final frames fade gradually from the frames before them - "
                              "not a truncated exposure - nothing trimmed")
            return 0, info
        info["n_trimmed"] = k
        info["reason"] = f"dropped {k} dark final frame(s)"
        return k, info
    finally:
        for t in tfs:
            t.close()


def write_trimmed_copy(src, dst, n_keep):
    """Copy the first n_keep pages of src to dst (pixel data only; Suite2p reads nothing
    else). Page by page, so a 2 GB TIF never has to fit in memory. The raw TIF is untouched."""
    import tifffile

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    with tifffile.TiffFile(str(src)) as tf, tifffile.TiffWriter(str(tmp), bigtiff=True) as tw:
        for i in range(n_keep):
            tw.write(tf.pages[i].asarray(), contiguous=True)
    os.replace(tmp, dst)
    with tifffile.TiffFile(str(dst)) as tf:
        if len(tf.pages) != n_keep:
            raise RuntimeError(f"trimmed copy {dst} has {len(tf.pages)} pages, expected {n_keep}")


def recording_id(stem, with_site=False):
    """Short recording ID from the filename stem: the well (B05, C11) when present.

    with_site=True appends the stage position (C02_s3) - used only when a folder holds
    several positions of the same well, so single-position plates keep their old names.
    """
    m = re.search(r"_([A-H][0-9]{2})(?:_s([0-9]+))?(?:_|$)", stem)
    if not m:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)[:60]
    return f"{m.group(1)}_s{m.group(2)}" if with_site and m.group(2) else m.group(1)


def assign_ids(bases):
    """{base stem: output folder ID}. Positions get their own ID (C02_s1, C02_s2 ...)
    only for wells that were filmed at more than one position in this folder."""
    per_well = {}
    for b in bases:
        per_well.setdefault(recording_id(b), []).append(b)
    return {b: recording_id(b, with_site=len(per_well[recording_id(b)]) > 1) for b in bases}


def pick_device(requested):
    if requested != "auto":
        return requested
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    # Apple-Silicon MPS lacks float64 -> Suite2p must stay on CPU there.
    return "cpu"


def um_per_pixel(tif_path):
    """Pixel size in micrometres from a MetaMorph/MetaSeries TIF, or None if absent."""
    import tifffile

    try:
        with tifffile.TiffFile(str(tif_path)) as tf:
            info = (tf.metaseries_metadata or {}).get("PlaneInfo", {})
    except Exception:
        return None
    x = info.get("spatial-calibration-x")
    if (info.get("spatial-calibration-state") and x and float(x) > 0
            and str(info.get("spatial-calibration-units", "")).lower() in ("um", "µm", "micron")):
        return float(x)
    return None


# What decides which cells Suite2p finds. A finished recording is reused only when
# all of these match what was asked for this time.
def wanted_detection(diameter_px, cellprob, flow, img):
    return {"algorithm": "cellpose", "cellpose_model": "cpsam", "img": img,
            "cellprob_threshold": float(cellprob), "flow_threshold": float(flow),
            "diameter": float(diameter_px)}


def previous_detection(plane0):
    """The detection settings a finished recording was made with (from its ops.npy),
    or None when they cannot be read (then the recording is left alone)."""
    try:
        ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
        d = ops["detection"]
        cs = d["cellpose_settings"]
        diam = np.atleast_1d(ops["diameter"]).astype(float)
        return {"algorithm": d["algorithm"], "cellpose_model": cs["cellpose_model"],
                "img": cs["img"], "cellprob_threshold": float(cs["cellprob_threshold"]),
                "flow_threshold": float(cs["flow_threshold"]), "diameter": float(diam[-1])}
    except Exception:
        return None


def same_detection(a, b):
    for k in a:
        if isinstance(a[k], float):
            if abs(a[k] - b[k]) > 1e-6:
                return False
        elif a[k] != b[k]:
            return False
    return True


def move_aside(folder: Path, stamp: str):
    """Rename an old suite2p/ output folder so a re-run starts fresh; never deletes."""
    if folder.exists():
        dest = folder.with_name(f"suite2p_previous_{stamp}")
        folder.rename(dest)
        return dest
    return None


# ── Freeze watcher ──────────────────────────────────────────────────────────
# The watcher (first copy of this script) and the worker (second copy, which does the
# work) talk through these environment variables and one small status file.
ENV_WORKER = "BATCH_SUITE2P_WORKER"        # "1" in the worker
ENV_WATCHER = "BATCH_SUITE2P_WATCHER"      # the watcher's process number
ENV_STATUS = "BATCH_SUITE2P_STATUS"        # path of the status file the worker writes
ENV_FINISHED = "BATCH_SUITE2P_FINISHED"    # JSON list: finished before a restart
ENV_GIVEN_UP = "BATCH_SUITE2P_GIVEN_UP"    # JSON list: froze too often, leave out
CPU_FLOOR = 0.005     # under 0.5% of one processor core counts as "not working"


def tell(**fields):
    """Worker: record what it is doing now, for the watcher. A no-op without a watcher."""
    path = os.environ.get(ENV_STATUS)
    if not path:
        return
    try:
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(fields, f)
        os.replace(tmp, path)
    except OSError:
        pass                                   # the watcher then just sees no change


def read_status(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def env_list(name):
    try:
        v = json.loads(os.environ.get(name) or "[]")
        return [str(x) for x in v] if isinstance(v, list) else []
    except ValueError:
        return []


def exit_if_watcher_gone():
    """Worker: stop when the watcher is gone, however it went (Stop button, kill, crash).

    A background thread waits for the watcher's process to end. It must NOT wait on the
    worker's standard input instead: on Windows a thread blocked reading that pipe stops
    Suite2p from loading at all (seen on GitHub's Windows machine, 2026-12-29)."""
    try:
        watcher = int(os.environ.get(ENV_WATCHER) or 0)
    except ValueError:
        watcher = 0
    if not watcher:
        return

    def wait():
        try:
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.WaitForSingleObject.restype = wintypes.DWORD
                k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                handle = k32.OpenProcess(0x00100000, False, watcher)       # SYNCHRONIZE
                if not handle:
                    return                       # cannot tell: carry on working
                if k32.WaitForSingleObject(handle, 0xFFFFFFFF) != 0:       # 0 = it ended
                    return
            else:
                while os.getppid() == watcher:   # a dead parent hands the worker on
                    time.sleep(2)
        except Exception:
            return
        os._exit(3)
    threading.Thread(target=wait, daemon=True).start()


def parse_ps_time(text):
    """Seconds from `ps -o time=`: '0:12.34' (macOS) or '[1-]00:00:12' (Linux)."""
    text = text.strip()
    if not text:
        return None
    days, _, rest = text.rpartition("-")
    secs = 0.0
    for part in rest.split(":"):
        secs = secs * 60 + float(part)
    return secs + 86400 * int(days or 0)


def cpu_seconds(pid):
    """Processor time a running process has used so far; None when it cannot be read."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.GetProcessTimes.restype = wintypes.BOOL
            k32.GetProcessTimes.argtypes = ([wintypes.HANDLE]
                                            + [ctypes.POINTER(wintypes.FILETIME)] * 4)
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = k32.OpenProcess(0x1000, False, int(pid))   # query limited information
            if not handle:
                return None
            try:
                made, ended, kernel, user = (wintypes.FILETIME() for _ in range(4))
                if not k32.GetProcessTimes(handle, ctypes.byref(made), ctypes.byref(ended),
                                           ctypes.byref(kernel), ctypes.byref(user)):
                    return None
                return sum((t.dwHighDateTime << 32) | t.dwLowDateTime
                           for t in (kernel, user)) / 1e7
            finally:
                k32.CloseHandle(handle)
        r = subprocess.run(["ps", "-o", "time=", "-p", str(int(pid))],
                           capture_output=True, text=True, timeout=20)
        return parse_ps_time(r.stdout)
    except Exception:
        return None


def clear_frozen(out, scratch, stamp):
    """After a freeze, put one recording's half-made output out of the way, so the next
    try starts from an empty folder. Deletes only the half-written data.bin (scratch that
    the next try rewrites); the rest is moved aside. Never touches a finished recording
    (one that has plane0/F.npy). Returns a line per thing it did."""
    did = []
    for base in dict.fromkeys([Path(scratch), Path(out)]):   # one folder without --fast-disk
        s2p = base / "suite2p"
        try:
            if not s2p.is_dir() or (s2p / "plane0" / "F.npy").is_file():
                continue
            binf = s2p / "plane0" / "data.bin"
            if binf.is_file():
                size = binf.stat().st_size
                binf.unlink()
                did.append(f"deleted the half-written data.bin ({size / 1e9:.2f} GB)")
            dest = s2p.with_name(f"suite2p_frozen_{stamp}")
            s2p.rename(dest)
            did.append(f"moved the half-made {s2p.name}/ to {dest.name}/")
        except OSError as e:
            did.append(f"could not clear {s2p}: {e}")
    return did


def stop_process(proc):
    """Ask a process to stop, then insist. True when it is gone."""
    for ask, wait in ((proc.terminate, 20), (proc.kill, 60)):
        if proc.poll() is not None:
            return True
        try:
            ask()
            proc.wait(timeout=wait)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return proc.poll() is not None


def watch(proc, status, freeze_s, poll_s):
    """Wait for the worker. True = it froze (no processor time used and nothing written
    for freeze_s); False = it ended by itself. An unreadable processor time counts as
    "working", so the worker is only ever stopped on positive evidence."""
    def written():
        st = read_status(status)
        sig = [st.get("rid")]
        if st.get("scratch"):
            try:
                b = os.stat(os.path.join(st["scratch"], "suite2p", "plane0", "data.bin"))
                sig += [b.st_size, b.st_mtime_ns]
            except OSError:
                pass
        return sig

    last_cpu, last_sig = cpu_seconds(proc.pid), written()
    quiet, before = 0.0, time.monotonic()
    while True:
        try:
            proc.wait(timeout=poll_s)
            return False
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        step = min(now - before, 2 * poll_s)       # a computer that slept adds one step
        before = now
        cpu, sig = cpu_seconds(proc.pid), written()
        working = cpu is None or last_cpu is None or cpu - last_cpu >= CPU_FLOOR * step
        quiet = 0.0 if (working or sig != last_sig) else quiet + step
        last_cpu, last_sig = cpu, sig
        if quiet >= freeze_s:
            return True


def say_now(text):
    print(text, flush=True)          # at once, also when the output goes to a log file


def supervise(cmd, freeze_s, retries, poll_s=None, say=say_now):
    """Run the worker `cmd`, restarting it when it freezes. Returns its exit code (1 when
    a recording was given up on). Raises OSError only if the worker cannot be started at
    all, before anything has run."""
    poll_s = poll_s or max(0.2, min(30.0, freeze_s / 6))
    folder = Path(tempfile.mkdtemp(prefix="batch_suite2p_"))
    status = folder / "status.json"
    finished, given_up, tries, restarts, idle_freezes = [], [], {}, 0, 0
    try:
        while True:
            if status.exists():
                status.unlink()
            env = dict(os.environ)
            env.update({ENV_WORKER: "1", ENV_STATUS: str(status), "PYTHONUNBUFFERED": "1",
                        ENV_WATCHER: str(os.getpid()),
                        ENV_FINISHED: json.dumps(finished), ENV_GIVEN_UP: json.dumps(given_up)})
            try:
                proc = subprocess.Popen([str(c) for c in cmd], env=env)
            except OSError as e:
                if not restarts:
                    raise                            # nothing has run yet: caller decides
                say(f"!! Could not start again after the freeze ({e}); stage 1 ends here.")
                return 1
            try:
                frozen = watch(proc, status, freeze_s, poll_s)
                gone = stop_process(proc) if frozen else True
            except BaseException:
                stop_process(proc)
                raise
            st = read_status(status)
            finished += [r for r in st.get("ok", []) if r not in finished]
            if not frozen:
                code = proc.returncode
                break
            rid = st.get("rid")
            say("\n" + "!" * 72)
            say(f"!! FROZEN: {rid or 'while reading the files'} - no processor use and nothing "
                f"written for {freeze_s / 60:g} min. Stopping it.")
            if not gone:
                say("!! It would not stop. Not starting a second one on top of it; stage 1 "
                    "ends here.")
                say("!" * 72)
                return 1
            if rid:
                tries[rid] = tries.get(rid, 0) + 1
                for line in clear_frozen(st.get("out", ""), st.get("scratch", ""),
                                         datetime.now().strftime("%Y%m%d-%H%M%S")):
                    say(f"!! {rid}: {line}")
                if tries[rid] > retries:
                    given_up.append(rid)
                    say(f"!! {rid} froze {tries[rid]} times - leaving it out and going on "
                        f"with the others.")
                else:
                    say(f"!! Starting {rid} again (try {tries[rid] + 1} of {retries + 1}).")
            else:
                idle_freezes += 1
                if idle_freezes > retries:
                    say(f"!! Froze {idle_freezes} times before any recording started; "
                        f"stage 1 ends here.")
                    say("!" * 72)
                    return 1
                say("!! Starting again.")
            say("!" * 72 + "\n")
            restarts += 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if restarts:
        say(f"\nStage 1 was restarted {restarts} time(s) after a freeze"
            + (f": {', '.join(tries)}." if tries else "."))
        if finished:
            say(f"Finished across all tries: {len(finished)} recording(s).")
    if given_up:
        say(f"FROZEN and left out: {', '.join(given_up)}. Run the folder again to retry.")
        code = code or 1
    return code


def build_settings(suite2p, fps, tau, diameter, device, delete_bin,
                   cellprob=0.0, flow=0.4, img="meanImg"):
    s = suite2p.default_settings()
    s["torch_device"] = device
    s["fs"] = float(fps)
    s["tau"] = float(tau)
    s["diameter"] = [float(diameter), float(diameter)]
    s["run"]["do_registration"] = 1
    s["run"]["do_regmetrics"] = False
    # Locked detection recipe: anatomical Cellpose on the mean image. Activity-based
    # `sparsery` misses quiet cells, and lowering its threshold adds false positives
    # that are not shape-separable -- so % active would be biased by detection.
    s["detection"]["algorithm"] = "cellpose"
    s["detection"]["cellpose_settings"]["cellpose_model"] = "cpsam"
    s["detection"]["cellpose_settings"]["img"] = img
    s["detection"]["cellpose_settings"]["flow_threshold"] = float(flow)
    s["detection"]["cellpose_settings"]["cellprob_threshold"] = float(cellprob)
    s["detection"]["cellpose_settings"]["cellpose_chan2"] = False
    s["classification"]["use_builtin_classifier"] = False
    s["extraction"]["neuropil_coefficient"] = 0.7
    s["io"]["delete_bin"] = bool(delete_bin)
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parent", help="Folder holding the .tif recordings.")
    ap.add_argument("--tau", type=float, default=0.25,
                    help="Calcium decay timescale (default 0.25, jGCaMP8s/Fluo-4).")
    ap.add_argument("--diameter", type=float, default=12.0,
                    help="Expected soma diameter in pixels (default 12).")
    ap.add_argument("--diameter-um", type=float, default=None,
                    help="Expected soma diameter in micrometres instead; converted to "
                         "pixels per recording from the TIF's own pixel size.")
    ap.add_argument("--cellprob-threshold", type=float, default=0.0,
                    help="Cellpose cell-probability threshold (default 0). Lower finds "
                         "more and fainter cells; higher finds fewer, clearer ones.")
    ap.add_argument("--flow-threshold", type=float, default=0.4,
                    help="Cellpose flow-error threshold (default 0.4). Higher keeps more "
                         "irregularly shaped objects; lower is stricter.")
    ap.add_argument("--img", default="meanImg",
                    choices=["meanImg", "max_proj", "max_proj / meanImg"],
                    help="Image Cellpose segments (default meanImg, the average image).")
    ap.add_argument("--profile-name", default=None,
                    help="Name of the detection profile, recorded with each recording.")
    ap.add_argument("--fps", type=float, default=None,
                    help="Override the frame rate for ALL recordings. Only use this "
                         "when the TIFs carry no timestamps.")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"],
                    help="Torch device for Cellpose (default auto).")
    ap.add_argument("--force", action="store_true",
                    help="Reprocess recordings that already have a plane0/F.npy.")
    ap.add_argument("--delete-bin", action="store_true",
                    help="Delete data.bin after each run (~630 MB each). Re-detection "
                         "would then need full re-registration.")
    ap.add_argument("--no-trim", action="store_true",
                    help="Do NOT drop dark final frames (truncated last exposures).")
    ap.add_argument("--dry-run", action="store_true",
                    help="List what would run, touch nothing.")
    ap.add_argument("--fast-disk", default=None, metavar="PATH",
                    help="Put Suite2p's scratch data.bin on a FAST local disk while the "
                         "results still land beside the TIFs. Use this whenever the "
                         "recordings live on a USB/flash/network drive -- registration "
                         "and detection hammer data.bin, and slow media dominates the "
                         "runtime. Needs ~700 MB free per concurrent recording.")
    ap.add_argument("--freeze-minutes", type=float, default=15.0,
                    help="Restart a recording that shows no sign of life for this many "
                         "minutes: no processor use and data.bin not growing (default "
                         "15). 0 turns the freeze watcher off.")
    ap.add_argument("--freeze-retries", type=int, default=2,
                    help="How many times one recording is started again after a freeze "
                         "before it is left out as FROZEN (default 2).")
    args = ap.parse_args()

    parent = Path(args.parent).expanduser().resolve()
    if not parent.is_dir():
        sys.exit(f"Not a folder: {parent}")

    # The real work runs in a second copy of this script; this copy only watches it and
    # restarts it after a freeze (see "Freezes" in the module docstring).
    worker = os.environ.get(ENV_WORKER) == "1"
    if worker:
        exit_if_watcher_gone()
    elif not args.dry_run and args.freeze_minutes > 0:
        try:
            sys.exit(supervise([sys.executable, Path(__file__).resolve(), *sys.argv[1:]],
                               args.freeze_minutes * 60, max(0, args.freeze_retries)))
        except OSError as e:                         # could not start a worker at all
            print(f"(freeze watcher unavailable: {e} - running without it)", flush=True)
    finished_before = env_list(ENV_FINISHED) if worker else []
    given_up = env_list(ENV_GIVEN_UP) if worker else []

    # "._name.tif" files are macOS metadata sidecars written on exFAT/FAT drives, not movies.
    tifs = sorted(p for p in parent.iterdir()
                  if p.is_file() and p.suffix.lower() in (".tif", ".tiff")
                  and not p.name.startswith("._"))
    if not tifs:
        sys.exit(f"No .tif files directly inside {parent}")

    groups = group_parts(tifs)
    print(f"Parent : {parent}")
    print(f"Found  : {len(tifs)} TIF(s) = {len(groups)} recording(s)\n")

    # Two different recordings with the same ID would write into the same folder.
    rid_of = assign_ids(groups)
    ids = {}
    for base in groups:
        ids.setdefault(rid_of[base], []).append(base)
    clash = {r: b for r, b in ids.items() if len(b) > 1}
    if clash:
        for r, b in clash.items():
            print(f"  ID {r} is claimed by: " + " | ".join(b))
        sys.exit("\nDifferent recordings map to the same output folder. Move one set "
                 "into its own folder and run each folder separately.")

    plan = []
    broken = []
    no_scale = []
    for base, parts in groups.items():
        rid = rid_of[base]
        out = parent / rid
        plane0 = out / "suite2p" / "plane0"
        fps, src, n, problem = read_true_fps(parts)
        if args.fps is not None:
            fps, src = args.fps, "--fps override"
        um_px = um_per_pixel(parts[0])
        if args.diameter_um is not None:
            diam = args.diameter_um / um_px if um_px else None
        else:
            diam = args.diameter
        # Finished = Suite2p output exists AND was made with the detection settings
        # asked for now. Different settings -> redo, so a changed profile can never
        # silently reuse the old cells.
        redo = False
        done = (plane0 / "F.npy").is_file()
        if done and diam is not None:
            prev = previous_detection(plane0)
            want = wanted_detection(diam, args.cellprob_threshold, args.flow_threshold, args.img)
            if prev is not None and not same_detection(want, prev):
                done, redo = False, True
        trim, trim_info = (0, dict(n_trimmed=0, reason="--no-trim")) if args.no_trim else (0, {})
        if not args.no_trim and not (done and not args.force):
            try:
                trim, trim_info = find_dark_tail(parts)
            except Exception as e:                       # unreadable -> do not guess
                trim, trim_info = 0, dict(n_trimmed=0, reason=f"could not check: {e}")
            if trim and trim >= len_pages(parts[-1]):
                trim, trim_info["reason"] = 0, "dark tail spans a split-file boundary - nothing trimmed"
                trim_info["n_trimmed"] = 0
        plan.append((parts, rid, out, done, fps, src, n, diam, um_px, redo, trim, trim_info))
        flag = ("SKIP (done)" if done and not args.force
                else "REDO (detection settings changed)" if redo else "run")
        rate = f"{fps:.3f} Hz ({src})" if fps else "NO RATE -> pass --fps"
        joined = f"  [{len(parts)} parts joined]" if len(parts) > 1 else ""
        dur = f"{n / fps:6.1f}s" if fps else "     ?"
        cell = ""
        if args.diameter_um is not None:
            cell = (f"  cell {args.diameter_um:g} um = {diam:.1f} px" if diam
                    else "  NO PIXEL SIZE in this TIF")
        print(f"  {rid:<12} {n:>5} frames {dur}  {rate:<34} {flag}{joined}{cell}")
        if trim:
            print(f"      trim: {trim_info['reason']} "
                  f"(last frames vs median {trim_info.get('last_frames_vs_median')})")
        elif trim_info.get("reason", "") not in ("", "no dark final frame", "--no-trim"):
            print(f"      note: {trim_info['reason']}")
        if problem:
            print(f"      !! {problem}")
            broken.append(rid)
        if diam is None:
            no_scale.append(rid)

    if broken:
        sys.exit(f"\nRefusing to run: {', '.join(broken)} could not be verified as one "
                 f"continuous recording. Check those files before going further.")
    if no_scale:
        sys.exit(f"\n{', '.join(no_scale)}: the TIF does not record its pixel size, so a "
                 f"cell size in micrometres cannot be converted. Give the cell size in "
                 f"pixels instead (--diameter).")
    missing_rate = [p for p in plan if p[4] is None and not (p[3] and not args.force)]
    if missing_rate:
        sys.exit("\nSome recordings have no readable frame rate. Pass --fps.")

    todo = [p for p in plan if args.force or not p[3]]
    if finished_before or given_up:
        # Restarted after a freeze: do not repeat what this run already finished (it
        # matters with --force), and leave out what froze too often.
        todo = [p for p in todo if p[1] not in finished_before and p[1] not in given_up]
        if given_up:
            print(f"\nLeft out after freezing repeatedly: {', '.join(given_up)}")
    print(f"\n{len(todo)} to process, {len(plan) - len(todo)} already done.")
    if args.dry_run:
        print("--dry-run: stopping here.")
        return
    if not todo and not given_up:
        print("Nothing to do.")
        return

    import suite2p

    device = pick_device(args.device)
    print(f"suite2p {suite2p.version} | device={device} | tau={args.tau} "
          f"| diameter={args.diameter_um if args.diameter_um is not None else args.diameter}"
          f"{' um' if args.diameter_um is not None else ' px'} | cellprob={args.cellprob_threshold}"
          f" | flow={args.flow_threshold} | img={args.img}\n")

    results = []
    ok_now = []
    for i, (parts, rid, out, _done, fps, src, n, diam, um_px, redo, trim, trim_info) in enumerate(todo, 1):
        print("=" * 72)
        print(f"[{i}/{len(todo)}] {rid}  ({n} frames @ {fps:.3f} Hz from {src})")
        print("=" * 72, flush=True)
        t0 = time.time()
        tell(rid=rid, out=str(out), ok=ok_now,
             scratch=str(Path(args.fast_disk).expanduser().resolve() / rid
                         if args.fast_disk else out))
        trimmed_copy = None
        try:
            if redo or args.force:
                # A re-run must start from an empty folder (see the module docstring).
                # The old CASCADE/metrics files move along with the old cells.
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                moved = move_aside(out / "suite2p", stamp)
                if moved:
                    print(f"  moved the earlier Suite2p output aside to {rid}/{moved.name}/")
                if args.fast_disk:
                    sc = Path(args.fast_disk).expanduser().resolve() / rid / "suite2p"
                    if move_aside(sc, stamp):
                        print("  moved the earlier scratch folder aside as well")
            out.mkdir(parents=True, exist_ok=True)
            # Scratch (data.bin) can live apart from the results: on slow media the
            # repeated data.bin reads during registration/detection dominate runtime.
            if args.fast_disk:
                scratch = Path(args.fast_disk).expanduser().resolve() / rid
                scratch.mkdir(parents=True, exist_ok=True)
            else:
                scratch = out
            inputs = list(parts)
            if trim:
                # Suite2p reads only pixels, so a trimmed copy of the LAST part replaces it.
                trimmed_copy = scratch / "_trimmed_input" / parts[-1].name
                print(f"Dropping {trim} dark final frame(s): writing {trimmed_copy}", flush=True)
                write_trimmed_copy(parts[-1], trimmed_copy, len_pages(parts[-1]) - trim)
                inputs[-1] = trimmed_copy
            db = suite2p.default_db()
            db.update(dict(
                data_path=[str(parts[0].parent)],
                file_list=[str(t) for t in inputs],  # in order; Suite2p concatenates
                look_one_level_down=False,
                input_format="tif",
                nplanes=1, nchannels=1, functional_chan=1,
                save_path0=str(out), fast_disk=str(scratch), save_folder="suite2p",
                batch_size=500,
            ))
            settings = build_settings(suite2p, fps, args.tau, diam, device, args.delete_bin,
                                      cellprob=args.cellprob_threshold,
                                      flow=args.flow_threshold, img=args.img)
            suite2p.run_s2p(db=db, settings=settings)

            plane0 = out / "suite2p" / "plane0"
            is_default = (args.diameter_um is None and args.diameter == 12.0
                          and args.cellprob_threshold == 0.0 and args.flow_threshold == 0.4
                          and args.img == "meanImg")
            record = {"profile": args.profile_name or (
                          "Lippmann iNeurons, 10X (built-in default)" if is_default
                          else "custom settings given on the command line"),
                      "cellpose_model": "cpsam", "img": args.img,
                      "diameter_px": float(diam),
                      "diameter_um": (round(float(diam) * um_px, 3) if um_px else None),
                      "um_per_px": um_px, "cellprob_threshold": args.cellprob_threshold,
                      "flow_threshold": args.flow_threshold, "tau": args.tau,
                      "written": datetime.now().isoformat(timespec="seconds")}
            (plane0 / "detection_settings.json").write_text(json.dumps(record, indent=2))
            iscell = np.load(plane0 / "iscell.npy")
            n_cells = int(iscell[:, 0].sum())
            n_written = int(np.load(plane0 / "F.npy", mmap_mode="r").shape[1])
            expected = (trim_info.get("n_frames_tif") or n) - trim
            if trim and n_written != expected:
                raise RuntimeError(f"Suite2p wrote {n_written} frames, expected {expected} "
                                   f"after dropping {trim}")
            (plane0 / "frame_trim.json").write_text(json.dumps(dict(
                trim_info, n_frames_suite2p=n_written, raw_tifs=[str(t) for t in parts],
                written=datetime.now().isoformat(timespec="seconds")), indent=1))
            note = f"  dropped {trim} dark final frame(s)" if trim else ""
            secs = time.time() - t0
            print(f"\n-> {rid}: {n_cells}/{iscell.shape[0]} cells in {secs:.0f}s{note}",
                  flush=True)
            results.append((rid, "ok", f"{n_cells} cells", secs, note.strip()))
            ok_now.append(rid)
        except Exception as e:
            traceback.print_exc()
            results.append((rid, "FAILED", str(e)[:80], time.time() - t0, ""))
        finally:
            if trimmed_copy is not None and trimmed_copy.exists():
                trimmed_copy.unlink()                    # a regenerable copy of raw data
            tell(rid=None, ok=ok_now)

    # Recordings left out after freezing repeatedly count as failed, in the same row
    # format, so everything that reads this summary sees them.
    results += [(rid, "FAILED", "froze repeatedly", 0.0, "") for rid in given_up]

    print("\n" + "=" * 72)
    print("SUMMARY")
    print("=" * 72)
    ok = 0
    for rid, status, detail, secs, note in results:
        ok += status == "ok"
        print(f"  {rid:<12} {status:<8} {detail:<20} {secs:>6.0f}s  {note}")
    print(f"\n{ok}/{len(results)} succeeded.")
    print(f"\nNext: launch the GUI and use Batch queue -> Scan a parent folder:")
    print(f"  {parent}")
    if ok != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""Leave out the first seconds of a recording, without touching the recording itself.

Why: some microscopes' pictures fade very fast in the first 20-30 seconds of a movie
(bleaching). The moving baseline cannot follow a fade that fast, so every cell seems to
fire at once at 0 s: a "network burst" at the very start, too many firings in the first
half minute, and togetherness that is too high. Leaving the start out removes that.

What it does: for one finished recording (<folder>/<ID>/suite2p/plane0) it writes a copy

    <folder>/<folder> (first N s left out)/<ID>/suite2p/plane0/

with the traces (F.npy, Fneu.npy, spks.npy) cut to start N seconds in, and the cell list,
the outlines and the settings copied as they are. Stages 2 and 3 then run on the copy
exactly as on any recording, so the copy folder opens in the app like any other folder.
The original recording is only read. Cell finding (stage 1) is not repeated: the cells
and the average picture are those of the whole movie.

The copy is made again when the original's traces or cell list have changed since.

    python tools/trim_start.py "<folder>" --seconds 20     # every finished recording

(numpy only; tools/analyze_folder.py --skip-start calls make() for each recording and
then analyzes the copy.)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

MARKER = "TRIMMED_START.json"
TRIM = ("F.npy", "Fneu.npy", "spks.npy")
COPY = ("iscell.npy", "iscell_suite2p.npy", "stat.npy", "cell_rule.json",
        "detection_settings.json", "frame_trim.json", "db.npy")
WATCH = ("F.npy", "Fneu.npy", "iscell.npy", "cell_rule.json", "stat.npy")
MIN_LEFT_S = 30.0          # what must remain of a movie after the cut
MAX_SECONDS = 600.0


class TrimProblem(Exception):
    """Something the person can understand and fix."""


def words(seconds: float) -> str:
    return f"first {float(seconds):g} s left out"


def folder_for(folder: Path, seconds: float) -> Path:
    """Where the copies of this folder's recordings go."""
    folder = Path(folder)
    return folder / f"{folder.name} ({words(seconds)})"


def read_marker(plane0: Path) -> dict | None:
    try:
        return json.loads((Path(plane0) / MARKER).read_text(encoding="utf-8"))
    except Exception:
        return None


def trimmed_seconds(folder: Path) -> float | None:
    """N when this folder is one of these copies, else None."""
    for marker in sorted(Path(folder).glob(f"*/suite2p/plane0/{MARKER}"))[:1]:
        try:
            return float(json.loads(marker.read_text(encoding="utf-8"))["seconds_removed"])
        except Exception:
            return None
    return None


def stamp(plane0: Path) -> dict:
    out = {}
    for name in WATCH:
        p = Path(plane0) / name
        if p.is_file():
            st = p.stat()
            out[name] = [st.st_size, st.st_mtime_ns]
    return out


def check_seconds(seconds) -> float:
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        raise TrimProblem("The number of seconds to leave out is not a number.")
    if not 0 < seconds <= MAX_SECONDS:
        raise TrimProblem(f"Leave out between 1 and {MAX_SECONDS:g} seconds.")
    return seconds


def make(src_plane0: Path, dst_rec: Path, seconds: float) -> tuple[bool, str]:
    """Write (or keep) the copy of one recording. Returns (made anew?, what happened)."""
    import numpy as np
    seconds = check_seconds(seconds)
    src, dst_rec = Path(src_plane0), Path(dst_rec)
    dst = dst_rec / "suite2p" / "plane0"
    if read_marker(src):
        raise TrimProblem("this recording already has its start left out")
    for name in ("F.npy", "Fneu.npy", "ops.npy", "iscell.npy", "stat.npy"):
        if not (src / name).is_file():
            raise TrimProblem(f"the recording has no {name}: was cell finding finished?")
    now = stamp(src)
    old = read_marker(dst)
    if old and old.get("source_stamp") == now and float(old.get("seconds_removed", -1)) == seconds \
            and all((dst / n).is_file() for n in ("F.npy", "Fneu.npy", "ops.npy", "iscell.npy")):
        return False, "copy without the start is up to date"

    ops = np.load(src / "ops.npy", allow_pickle=True).item()
    fs = float(ops["fs"])
    F = np.load(src / "F.npy", mmap_mode="r")
    n = int(F.shape[1])
    k = int(round(seconds * fs))
    if (n - k) / fs < MIN_LEFT_S:
        raise TrimProblem(f"the movie is {n / fs:.0f} s long: leaving out the first {seconds:g} s "
                          f"would leave {max(0.0, (n - k) / fs):.0f} s, and at least "
                          f"{MIN_LEFT_S:g} s are needed")
    if dst_rec.exists():
        # Only ever clear a folder this tool wrote itself.
        if not old:
            raise TrimProblem(f"{dst_rec} exists but was not made by this program; move it away")
        shutil.rmtree(dst_rec)
    dst.mkdir(parents=True)
    for name in TRIM:
        if (src / name).is_file():
            a = np.load(src / name, mmap_mode="r")
            if a.shape[1] != n:
                raise TrimProblem(f"{name} has {a.shape[1]} frames but F.npy has {n}")
            np.save(dst / name, np.ascontiguousarray(a[:, k:]))
    for name in COPY:
        if (src / name).is_file():
            shutil.copy2(src / name, dst / name)
    ops = dict(ops)
    ops["nframes"] = n - k
    ops["trimmed_start_frames"] = k
    ops["trimmed_start_seconds"] = seconds
    np.save(dst / "ops.npy", ops, allow_pickle=True)
    (dst / MARKER).write_text(json.dumps({
        "source": str(src), "source_stamp": now, "seconds_removed": seconds, "frames_removed": k,
        "fs": fs, "frames_left": n - k, "made": datetime.now().isoformat(timespec="seconds"),
        "why": "a picture that fades fast at the start of a movie fakes a burst at 0 s; "
               "see tools/trim_start.py"}, indent=2), encoding="utf-8")
    return True, f"left out the first {seconds:g} s ({k} of {n} frames at {fs:g} per second)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="Folder holding the <ID>/suite2p/plane0 recordings.")
    ap.add_argument("--seconds", type=float, required=True)
    a = ap.parse_args()
    folder = Path(a.folder).expanduser().resolve()
    out = folder_for(folder, a.seconds)
    bad = 0
    for plane0 in sorted(folder.glob("*/suite2p/plane0")):
        rid = plane0.parent.parent.name
        try:
            _, what = make(plane0, out / rid, a.seconds)
            print(f"{rid}: {what}")
        except TrimProblem as e:
            bad += 1
            print(f"{rid}: NOT DONE - {e}")
    print(f"Copies are in: {out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

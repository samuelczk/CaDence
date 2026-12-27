#!/usr/bin/env python
"""Traces and firing times of one analysed recording, for the app's cell viewer.

The metrics workbook keeps one number per cell, not the trace or the moments it fired.
This rebuilds both the way the analysis did, with the SAME functions and settings
(pipeline/pipeline_fixes.py and the defaults of pipeline/event_analysis_template.ipynb),
so the viewer shows what the numbers were made from. It also keeps the togetherness score
(STTC) of every PAIR of cells that the analysis counted, for the viewer's network picture.
It then checks itself: the firing counts it gets must equal the workbook's, cell by cell
(`counts_match`), and each cell's average togetherness must too (`pairs_match`). It never changes the analysis or its files; it only writes

    <plane0>/viewer_data.npz

Run in the `analysis` environment (it needs CASCADE's spike placement for GCaMP):

    python tools/viewer_data.py "<recording>/suite2p/plane0"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "pipeline"))
import pipeline_fixes as pf  # noqa: E402

VERSION = 2
# The template's defaults (pipeline/event_analysis_template.ipynb, first code cell).
BASELINE_PERCENTILE, BASELINE_WINDOW_SEC, BASELINE_STEP_SEC = 8, None, 1.0
SMOOTH_WINDOW_SEC, THRESHOLD_STD, MIN_PROMINENCE_STD, MIN_DISTANCE_SEC = 0.5, 3.0, 1.0, 1.0
CASCADE_SEED = 0
STTC_WINDOW_SEC, STTC_MIN_EVENTS = 0.5, 5


def find_workbook(plane0: Path) -> Path | None:
    rid = plane0.parent.parent.name
    for name in (f"{rid}_metrics.xlsx", f"{plane0.parent.parent.parent.name}_{rid}_metrics.xlsx"):
        if (plane0 / name).is_file():
            return plane0 / name
    return None


def workbook_counts(xlsx: Path) -> dict:
    """{Suite2p outline number: firings} from the workbook's Per_Cell sheet."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        rows = wb["Per_Cell"].iter_rows(values_only=True)
        head = list(next(rows))
        i_roi, i_n = head.index("original_suite2p_roi_index"), head.index("n_events")
        return {int(r[i_roi]): int(r[i_n]) for r in rows if r[i_roi] is not None}
    finally:
        wb.close()


def workbook_togetherness(xlsx: Path) -> dict:
    """{Suite2p outline number: average togetherness} from the workbook's Synchrony sheet."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        rows = wb["Synchrony"].iter_rows(values_only=True)
        head = list(next(rows))
        i_roi, i_s = head.index("original_suite2p_roi_index"), head.index("mean_STTC_gated")
        out = {}
        for r in rows:
            if r[i_roi] is None:
                continue
            try:
                out[int(r[i_roi])] = float(r[i_s])
            except (TypeError, ValueError):
                out[int(r[i_roi])] = float("nan")
        return out
    finally:
        wb.close()


def pair_scores(frames, counts, roi, n_frames, det_fps):
    """Togetherness (STTC) of each pair the analysis counted: both cells fired >= 5 times.

    Same call and settings as the template's synchrony step. Returns the pairs as outline
    numbers with their score, and each cell's average over its counted pairs."""
    act = np.where(counts >= 1)[0]
    if len(act) < 2:
        return np.zeros(0, np.int32), np.zeros(0, np.int32), np.zeros(0, np.float32), {}
    dt = max(1, int(round(STTC_WINDOW_SEC * det_fps)))
    M = pf.sttc_matrix([np.asarray(frames[i], int) for i in act], int(n_frames), dt)
    gate = pf.sttc_pair_mask(counts[act].astype(float), STTC_MIN_EVENTS)
    G = np.where(gate, M, np.nan)
    n = np.isfinite(G).sum(1)
    per_cell = np.where(n > 0, np.nansum(G, axis=1) / np.maximum(n, 1), np.nan)
    iu = np.triu_indices(len(act), 1)
    ok = gate[iu] & np.isfinite(M[iu])
    return (roi[act[iu[0][ok]]].astype(np.int32), roi[act[iu[1][ok]]].astype(np.int32),
            M[iu][ok].astype(np.float32), {int(roi[a]): float(v) for a, v in zip(act, per_cell)})


def build(plane0: Path) -> dict:
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import find_peaks

    F = np.load(plane0 / "F.npy", allow_pickle=True)
    Fneu = np.load(plane0 / "Fneu.npy", allow_pickle=True)
    iscell = np.load(plane0 / "iscell.npy", allow_pickle=True)
    ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
    fps = float(ops["fs"])
    neuropil = float(ops.get("neucoeff", 0.7))
    cfg = plane0.parent.parent / "config.json"
    if cfg.is_file():       # what run_pipeline passed to the template
        try:
            v = json.loads(cfg.read_text()).get("neuropil_coeff")
            neuropil = float(v) if v is not None else neuropil
        except Exception:
            pass

    mask = iscell[:, 0].astype(bool)
    roi = np.where(mask)[0]
    dff_full, _ = pf.rolling_baseline_dff(
        F[mask], Fneu[mask], fs=fps, percentile=BASELINE_PERCENTILE,
        window_sec=BASELINE_WINDOW_SEC, step_sec=BASELINE_STEP_SEC, neuropil_coeff=neuropil)
    dff = np.nan_to_num(dff_full, nan=0.0)
    n_cells = dff.shape[0]

    use_cascade = (plane0 / "cascade_spike_prob.npy").is_file()
    source = "dF/F0"
    if use_cascade:
        cprob, det_fps, meta = pf.load_cascade_output(str(plane0))
        if cprob.shape[0] != n_cells:
            use_cascade = False
    if use_cascade:
        spikes = pf.cascade_discrete_spikes(cprob, meta.get("model"), random_seed=CASCADE_SEED)
        frames = spikes["event_frames"]
        source = "CASCADE discrete spikes (calibrated)"
    else:
        det_fps = fps
        sw = int(round(SMOOTH_WINDOW_SEC * fps))
        det = uniform_filter1d(dff, sw, axis=1, mode="constant", cval=0.0) if sw > 1 else dff.copy()
        base = np.nanmedian(det, axis=1)
        mad = np.nanmedian(np.abs(det - base[:, None]), axis=1)
        sigma = np.where(mad > 0, 1.4826 * mad, np.nanstd(det, axis=1))
        sigma = np.where(sigma > 0, sigma, 1e-12)
        dist = max(1, int(round(MIN_DISTANCE_SEC * det_fps)))
        frames = [find_peaks(det[i], height=base[i] + THRESHOLD_STD * sigma[i],
                             prominence=max(MIN_PROMINENCE_STD * sigma[i], 1e-9),
                             distance=dist)[0] for i in range(n_cells)]

    counts = np.array([len(f) for f in frames], int)
    times = [np.asarray(f, float) / det_fps for f in frames]
    xlsx = find_workbook(plane0)
    match, why = False, "this recording has no workbook yet"
    if xlsx is not None:
        try:
            want = workbook_counts(xlsx)
            got = {int(r): int(c) for r, c in zip(roi, counts)}
            match = want == got
            why = "" if match else (
                f"{sum(want.get(k) != v for k, v in got.items())} of {len(got)} cells have a "
                "different number of firings here than in the workbook")
        except Exception as exc:
            why = f"the workbook could not be read ({exc})"
    n_det = cprob.shape[1] if use_cascade else dff.shape[1]
    pair_a, pair_b, pair_s, mine = pair_scores(frames, counts, roi, n_det, det_fps)
    pairs_match = False
    if xlsx is not None:
        try:
            want = workbook_togetherness(xlsx)
            both = [(want[k], v) for k, v in mine.items() if k in want]
            pairs_match = bool(both) and all(
                (np.isnan(a) and np.isnan(b)) or abs(a - b) < 1e-4 for a, b in both)
        except Exception:
            pairs_match = False
    return {
        "pair_a": pair_a, "pair_b": pair_b, "pair_score": pair_s, "pairs_match": pairs_match,
        "version": VERSION, "fps": fps, "roi": roi.astype(np.int32),
        "dff": dff.astype(np.float32),
        "event_times": np.concatenate(times) if times else np.zeros(0),
        "event_offsets": np.concatenate([[0], np.cumsum(counts)]).astype(np.int64),
        "source": source, "counts_match": bool(match), "mismatch": why,
        "workbook_mtime": xlsx.stat().st_mtime if xlsx else 0.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plane0", help="The recording's suite2p/plane0 folder.")
    ap.add_argument("--out", default=None, help="Default: <plane0>/viewer_data.npz")
    args = ap.parse_args()
    plane0 = Path(args.plane0).expanduser().resolve()
    if not (plane0 / "F.npy").is_file():
        sys.exit(f"Not an analysed recording (no F.npy): {plane0}")
    data = build(plane0)
    out = Path(args.out) if args.out else plane0 / "viewer_data.npz"
    tmp = out.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **data)
    tmp.replace(out)
    print(json.dumps({"out": str(out), "cells": int(len(data["roi"])),
                      "firings": int(data["event_offsets"][-1]), "source": data["source"],
                      "counts_match": data["counts_match"], "mismatch": data["mismatch"],
                      "pairs": int(len(data["pair_score"])), "pairs_match": data["pairs_match"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

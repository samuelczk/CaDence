#!/usr/bin/env python
"""How clumped are the cells in each recording? Measured from each recording's average picture.

The activity analysis says how cells fire; it says nothing about how they sit. Cells that
pile up into clumps are a common reason a well gives few usable single cells. Positions of
the detected cells are a poor basis for measuring that: cell finding misses many cells in
bright, hazy parts of a field, so their spacing partly measures detection gaps. This works
on the picture itself. Nothing in the analysis is changed and nothing is run again; it
reads what cell finding already wrote (ops.npy with the average picture, stat.npy,
iscell.npy, cell_rule.json).

Per recording:
  1. flatten the lighting: divide the average picture by its local background (20th
     percentile in a ~150 um window), so a bright corner is not mistaken for a clump;
  2. "cell material" = pixels brighter than background by > 3 x that picture's own noise (MAD);
  3. "local density" = share of cell-material pixels within ~10 um (Gaussian);
  4. a clump = a connected area >= 1500 um^2 (~ 6-10 cells) where that density is >= 30%.
All sizes are in micrometres (pixel size from cell_rule.json), so 10X and 20X are both
handled, but a 20X field is a quarter of the area of a 10X field: compare wells within a
plate, or plates filmed at the same magnification, never across magnifications. Fields
where fewer than --min-cells cells were found (well edge, empty or blurry) are left out.

Measures (one value per well; a well filmed in several places, C02_s1..s4, is pooled):
  Clumped (% of cell material inside clumps)   - the headline; 0 = all spread out, 100 = all clumped
  Field covered by clumps (%), Field covered by cell material (%), Clumps per mm2,
  Typical clump size (um across)               - median equivalent diameter of the clumps
  Analysed cells sitting in clumps (%)         - share of the cells the activity analysis used

What it writes, into <folder>/RESULTS/clumping/ (or --out-dir):
  clumping.json           every recording's numbers and every well's pooled numbers
  overlays/<rec>.png      the flattened picture with the clumps in red, for checking by eye
  masks/<rec>.png         the clumps alone on a see-through background (the app lays this
                          over the picture)
  all_recordings.png      every overlay on one sheet

With --into <workbook> it also adds the numbers to a comparison workbook made by
tools/compare_plate.py (the groups are read from that workbook):
  Key Numbers - a "HOW CLUMPED THE CELLS ARE" section under the activity rows, with group mean/SD
  Statistics  - the same Welch t-tests as the activity rows, as their own family of tests, plus the
                headline corrected for how crowded the field is (clumping rises with crowding)
  Graphs      - one dot plot per clumping measure, after the activity graphs
  Quadrants   - per-place clumping, where the sheet exists
  Notes       - method, settings, fields left out, caveats (and any --note lines)
compare_plate.py does not know about clumping: remaking a workbook with it drops these
rows, so run this again afterwards (the app does both every time). It refuses a workbook
that already has them.

The measuring part is the lab's tools/clumping.py, unchanged (same settings, same steps).

Usage (analysis environment):
    python tools/clumping.py "<folder>"
    python tools/clumping.py "<folder>" --into "<folder>/RESULTS/<name>_plate_comparison.xlsx"
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

VERSION = 1
SETTINGS = dict(background_window_um=150, background_percentile=20, presmooth_um=1.4,
                bright_noise_multiple=3.0, density_sigma_um=10.0, clump_density=0.30,
                min_clump_area_um2=1500.0)
MEASURES = ["Clumped (% of cell material inside clumps)", "Field covered by clumps (%)",
            "Field covered by cell material (%)", "Clumps per mm2", "Typical clump size (um across)",
            "Analysed cells sitting in clumps (%)"]
PCT = {MEASURES[0], MEASURES[1], MEASURES[2], MEASURES[5]}
MEANING = {
    MEASURES[0]: "Share of the cells in the picture that sit in tight clusters (clumps), from the movie's "
                 "average picture. 0% = all spread out, 100% = all in clumps. Rises with how crowded the "
                 "field is: Statistics also gives a comparison corrected for that.",
    MEASURES[1]: "Share of the picture covered by clumps.",
    MEASURES[2]: "Share of the picture covered by cells (bright material): a rough 'how crowded' number.",
    MEASURES[3]: "Number of separate clumps per square millimetre of picture.",
    MEASURES[4]: "Median width of the clumps, in micrometres (one cell is roughly 15 um across).",
    MEASURES[5]: "Share of the cells used for the activity numbers above that sit inside a clump. Depends "
                 "on which cells the detection found.",
}
SECTION = "HOW CLUMPED THE CELLS ARE (from each movie's average picture)"
POS_RE = re.compile(r"^([A-H][0-9]{2})(?:_s([0-9]+))?$")
MIN_CELLS = 5


# ---------------------------------------------------------------- measuring (as in the lab's tool)
def pixel_size(p0):
    for name, key in (("cell_rule.json", "um_per_px"), ("detection_settings.json", "um_per_px")):
        f = p0 / name
        if f.exists():
            try:
                v = json.loads(f.read_text()).get(key)
            except ValueError:
                v = None
            if v:
                return float(v)
    return None


def clump_maps(mean_img, um, s=SETTINGS):
    """Return (flat image, cell-material mask, clump mask, list of clump areas in um^2)."""
    m = mean_img.astype(float)
    k = 4                                                     # background on a 4x smaller copy, for speed
    small = m[::k, ::k]
    bg = ndi.percentile_filter(small, s["background_percentile"],
                               size=max(3, int(round(s["background_window_um"] / um / k))))
    bg = ndi.gaussian_filter(bg, 4)
    bg = ndi.zoom(bg, (m.shape[0] / bg.shape[0], m.shape[1] / bg.shape[1]), order=1)[:m.shape[0], :m.shape[1]]
    flat = ndi.gaussian_filter(m, max(0.5, s["presmooth_um"] / um)) / np.maximum(bg, 1e-9)
    flat /= np.median(flat)
    noise = np.median(np.abs(flat - 1)) * 1.4826
    bright = ndi.binary_opening(flat > 1 + s["bright_noise_multiple"] * noise)   # drop lone noise pixels
    density = ndi.gaussian_filter(bright.astype(float), s["density_sigma_um"] / um)
    lab, n = ndi.label(density >= s["clump_density"])
    areas = ndi.sum(np.ones_like(lab), lab, np.arange(1, n + 1)) * um * um if n else np.array([])
    keep = np.where(areas >= s["min_clump_area_um2"])[0] + 1
    return flat, bright, np.isin(lab, keep), areas[keep - 1] if len(keep) else np.array([])


def measure_picture(mean_img, um):
    """The counts behind every measure, for one picture (no cells: see measure)."""
    flat, bright, clump, areas = clump_maps(mean_img, um)
    raw = dict(bright_px=int(bright.sum()), bright_in_clump_px=int((bright & clump).sum()),
               clump_px=int(clump.sum()), field_px=int(clump.size), um=um, n_clumps=len(areas),
               clump_diams=[float(d) for d in 2 * np.sqrt(areas / np.pi)], cells=0, cells_in_clump=0)
    return flat, clump, raw


def measure(p0, um):
    ops = np.load(p0 / "ops.npy", allow_pickle=True).item()
    flat, clump, raw = measure_picture(ops["meanImg"], um)
    try:
        st = np.load(p0 / "stat.npy", allow_pickle=True)
        ic = np.load(p0 / "iscell.npy")[:, 0] > 0
        yx = np.array([s["med"] for s in st], int)[ic]
        if len(yx):
            raw["cells"] = len(yx)
            raw["cells_in_clump"] = int(clump[np.clip(yx[:, 0], 0, clump.shape[0] - 1),
                                              np.clip(yx[:, 1], 0, clump.shape[1] - 1)].sum())
    except FileNotFoundError:
        pass
    return flat, clump, raw


def pooled(raws):
    """One well's numbers from one or more recordings (places of a well are pooled, not averaged)."""
    b = sum(r["bright_px"] for r in raws); bc = sum(r["bright_in_clump_px"] for r in raws)
    c = sum(r["clump_px"] for r in raws); f = sum(r["field_px"] for r in raws)
    area_mm2 = sum(r["field_px"] * r["um"] ** 2 for r in raws) / 1e6
    diams = [d for r in raws for d in r["clump_diams"]]
    cells = sum(r["cells"] for r in raws); cic = sum(r["cells_in_clump"] for r in raws)
    return {MEASURES[0]: 100 * bc / b if b else np.nan, MEASURES[1]: 100 * c / f,
            MEASURES[2]: 100 * b / f, MEASURES[3]: sum(r["n_clumps"] for r in raws) / area_mm2,
            MEASURES[4]: float(np.median(diams)) if diams else np.nan,
            MEASURES[5]: 100 * cic / cells if cells else np.nan}


# ---------------------------------------------------------------- pictures
def overlay(flat, clump, path=None, size=512):
    """The flattened picture, clumps tinted red, as an RGB array in 0..1 (saved when path is given)."""
    k = max(1, flat.shape[0] // size)
    f = flat[::k, ::k]; c = clump[::k, ::k]
    lo, hi = np.percentile(f, [1, 99.7]); g = np.clip((f - lo) / (hi - lo + 1e-9), 0, 1)
    rgb = np.dstack([g, g, g]); rgb[c] = rgb[c] * 0.5 + np.array([0.5, 0, 0])
    if path is not None:
        from PIL import Image
        Image.fromarray((rgb * 255).round().astype(np.uint8), "RGB").save(path)
    return rgb


def mask_image(clump):
    """The clumps alone as an RGBA array: a see-through red fill with a solid red rim."""
    out = np.zeros(clump.shape + (4,), np.uint8)
    out[clump] = (240, 70, 60, 70)
    rim = clump & ~ndi.binary_erosion(clump, iterations=max(1, clump.shape[0] // 512))
    out[rim] = (255, 92, 80, 235)
    return out


def save_mask(clump, path):
    from PIL import Image
    Image.fromarray(mask_image(clump), "RGBA").save(path, optimize=True)


def clean(v):
    """A number JSON can hold (no NaN)."""
    if isinstance(v, (float, np.floating)):
        return None if not np.isfinite(v) else round(float(v), 4)
    if isinstance(v, np.integer):
        return int(v)
    return v


# ---------------------------------------------------------------- a whole folder
def stamp_of(p0):
    """Changes when the recording's picture, its cells or its pixel size change."""
    out = 0.0
    for name in ("ops.npy", "iscell.npy", "stat.npy", "cell_rule.json", "detection_settings.json"):
        try:
            out = max(out, (p0 / name).stat().st_mtime)
        except OSError:
            pass
    return round(out, 3)


def recordings_of(folder):
    return [(p0.parent.parent.name, p0) for p0 in sorted(folder.glob("*/suite2p/plane0"))
            if (p0 / "ops.npy").exists() and not p0.parent.parent.name.startswith(".")]


def measure_folder(folder, out_dir, min_cells=MIN_CELLS, um_override=None, say=print):
    """Measure every recording of a folder. Returns (summary dict, {well: (raws, values)})."""
    (out_dir / "overlays").mkdir(parents=True, exist_ok=True)
    (out_dir / "masks").mkdir(parents=True, exist_ok=True)
    try:                    # an earlier run: a recording that has not changed is not measured again
        old = json.loads((out_dir / "clumping.json").read_text(encoding="utf-8"))
        old = old["recordings"] if (old.get("version"), old.get("settings")) == (VERSION, SETTINGS) else {}
    except Exception:
        old = {}
    recs, by_unit, thumbs, um_seen, skipped = {}, {}, [], set(), []
    for rid, p0 in recordings_of(folder):
        mm = POS_RE.match(rid)
        unit = mm.group(1) if mm else rid
        entry = {"unit": unit, "stamp": stamp_of(p0), "used": False, "why": "", "um_per_px": None}
        recs[rid] = entry
        um = um_override or pixel_size(p0)
        if not um:
            entry["why"] = "no pixel size recorded for this recording"
            say(f"{rid:10s} SKIPPED - no pixel size")
            continue
        um_seen.add(round(um, 4))
        pic, mask, was = out_dir / "overlays" / f"{rid}.png", out_dir / "masks" / f"{rid}.png", old.get(rid) or {}
        if (was.get("raw") and was.get("stamp") == entry["stamp"] and was["raw"].get("um") == um
                and pic.exists() and mask.exists()):
            from PIL import Image
            raw, shape = was["raw"], (was["height"], was["width"])
            rgb = np.asarray(Image.open(pic).convert("RGB"), float) / 255
        else:
            try:
                flat, clump, raw = measure(p0, um)
            except Exception as exc:              # e.g. a file that is still being written
                entry["why"] = f"its picture could not be read ({type(exc).__name__})"
                entry["stamp"] = None
                say(f"{rid:10s} SKIPPED - {exc}")
                continue
            rgb, shape = overlay(flat, clump, pic), clump.shape
            save_mask(clump, mask)
        one = pooled([raw])
        entry.update(um_per_px=round(um, 4), width=int(shape[1]), height=int(shape[0]),
                     cells=raw["cells"], n_clumps=raw["n_clumps"], raw=raw,
                     values={m: clean(one[m]) for m in MEASURES})
        if (p0 / "iscell.npy").exists() and raw["cells"] < min_cells:
            entry["why"] = (f"only {raw['cells']} cells were found here (well edge, empty or blurry), "
                            "so the picture is not a fair sample")
            skipped.append(f"{rid} ({raw['cells']} cells)")
            thumbs.append((rid, None, rgb))
            say(f"{rid:10s} LEFT OUT - only {raw['cells']} cells found")
            continue
        entry["used"] = True
        by_unit.setdefault(unit, []).append(raw)
        thumbs.append((rid, one[MEASURES[0]], rgb))
        say(f"{rid:10s} clumped {one[MEASURES[0]]:5.1f}%  clumps {raw['n_clumps']}")
    units = {u: {"values": {m: clean(v) for m, v in pooled(raws).items()}, "fields": len(raws)}
             for u, raws in by_unit.items()}
    summary = {"version": VERSION, "made": time.strftime("%Y-%m-%d %H:%M"), "settings": SETTINGS,
               "min_cells": min_cells, "measures": MEASURES, "percent_measures": sorted(PCT),
               "meaning": MEANING, "pixel_sizes": sorted(um_seen), "left_out": skipped,
               "recordings": recs, "units": units}
    try:
        contact_sheet(thumbs, out_dir / "all_recordings.png")
    except Exception as exc:                      # a picture for the eye; the numbers do not need it
        say(f"(the sheet with every overlay was not made: {exc})")
    (out_dir / "READ_ME.txt").write_text(
        "Clumping: how much the cells sit in tight clusters (made by tools/clumping.py).\n"
        "overlays/<recording>.png = the recording's average picture with its uneven lighting\n"
        "flattened; red = called a clump. all_recordings.png = every overlay on one sheet.\n"
        "masks/ = the same clumps on a see-through background (the app lays them over the picture).\n"
        "clumping.json = the numbers. Check the pictures before trusting a surprising number.\n",
        encoding="utf-8")
    tmp = out_dir / "clumping.json.tmp"
    tmp.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    tmp.replace(out_dir / "clumping.json")
    return summary, {u: (raws, pooled(raws)) for u, raws in by_unit.items()}


def contact_sheet(thumbs, path):
    if not thumbs:
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    n = len(thumbs); cols = min(8, n); nr = int(np.ceil(n / cols))
    fig, axs = plt.subplots(nr, cols, figsize=(cols * 3, nr * 3.3), dpi=80, squeeze=False)
    for ax in axs.flat:
        ax.axis("off")
    for ax, (rid, pct, rgb) in zip(axs.flat, thumbs):
        ax.imshow(rgb)
        ax.set_title(f"{rid}  " + ("left out: too few cells" if pct is None else f"{pct:.0f}% clumped"),
                     fontsize=10)
    fig.suptitle("Red = called a clump. Title: recording, % of cell material inside clumps", fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.5 / (nr * 3.3)))
    fig.savefig(path)
    plt.close(fig)


# ---------------------------------------------------------------- adding to a comparison workbook
def read_layout(ws):
    """Groups and columns of a compare_plate Key Numbers sheet."""
    spans = {}
    for mr in ws.merged_cells.ranges:
        if mr.min_row == 1 and mr.max_row == 1:
            spans[str(ws.cell(1, mr.min_col).value).split("  (n =")[0].strip()] = (mr.min_col, mr.max_col)
    groups = dict(sorted(spans.items(), key=lambda kv: kv[1][0]))
    plan, note_col = [], None
    for c in range(2, ws.max_column + 1):
        lab = ws.cell(2, c).value
        if lab == "What it means":
            note_col = c
            continue
        g = next((n for n, (a, b) in groups.items() if a <= c <= b), None)
        if g is not None:
            kind = "mean" if lab == f"{g} mean" else "sd" if lab == f"{g} sd" else "well"
            plan.append((kind, g, lab, c))
    if len(groups) < 2 or note_col is None:
        raise SystemExit("Key Numbers does not look like a compare_plate.py workbook")
    return groups, plan, note_col


def end_of_block(ws, first):
    r = first
    while ws.cell(r + 1, 1).value not in (None, ""):
        r += 1
    return r


def shift_down(ws, start, n):
    """Move rows start..end down n rows (text footnotes only), keeping row heights and merges."""
    from openpyxl.utils import get_column_letter as L
    if ws.max_row < start:
        return
    merged = [m for m in list(ws.merged_cells.ranges) if m.min_row >= start]
    for m in merged:
        ws.unmerge_cells(str(m))
    heights = {r: ws.row_dimensions[r].height for r in range(start, ws.max_row + 1)}
    ws.move_range(f"A{start}:{L(ws.max_column)}{ws.max_row}", rows=n)
    for r in sorted(heights, reverse=True):
        ws.row_dimensions[r + n].height = heights[r]
        ws.row_dimensions[r].height = None
    for m in merged:
        ws.merge_cells(start_row=m.min_row + n, start_column=m.min_col, end_row=m.max_row + n,
                       end_column=m.max_col)


def corrected_difference(rows, gw, ga, gb, min_n):
    """Headline clumping, group gb minus ga, adjusted for how much of the field is cell material."""
    from scipy import stats
    ws_ = [w for w in gw[ga] + gw[gb] if w in rows and np.isfinite(rows[w][1][MEASURES[0]])]
    if min(sum(w in gw[ga] for w in ws_), sum(w in gw[gb] for w in ws_)) < min_n:
        return None
    y = np.array([rows[w][1][MEASURES[0]] for w in ws_]) / 100
    X = np.column_stack([np.ones(len(ws_)), [float(w in gw[gb]) for w in ws_],
                         [rows[w][1][MEASURES[2]] / 100 for w in ws_]])
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    res = y - X @ b; dof = len(y) - 3
    if dof < 1:
        return None
    se = np.sqrt(np.diag(res @ res / dof * np.linalg.inv(X.T @ X)))
    return b[1], 2 * stats.t.sf(abs(b[1] / se[1]), dof), len(ws_)


def add_to_workbook(book, plate, rows, rec_pct, skipped, um_seen, pics, min_cells, notes=()):
    """Add the clumping rows to a compare_plate workbook. Returns a short summary for the app."""
    from openpyxl import load_workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.utils import get_column_letter as L
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import compare_plate as cp   # same cell style, t-test and graph look as the activity rows

    wb = load_workbook(book)
    kn = wb["Key Numbers"]
    if any(kn.cell(r, 1).value == MEASURES[0] for r in range(1, kn.max_row + 1)):
        raise SystemExit(f"{book.name} already has clumping rows - remake it with compare_plate.py first")
    groups, plan, note_col = read_layout(kn)
    gnames = list(groups)
    fills = {g: cp.GROUP_FILLS[i % len(cp.GROUP_FILLS)] for i, g in enumerate(gnames)}
    gw = {g: [lab for k, gg, lab, c in plan if k == "well" and gg == g] for g in gnames}
    wcol = {lab: c for k, g, lab, c in plan if k == "well"}
    missing = [w for w in wcol if w not in rows]

    # ---- Key Numbers: section under the activity rows; footnotes move down
    last = end_of_block(kn, 3)
    shift_down(kn, last + 1, 1 + len(MEASURES))
    h = last + 1
    kn.merge_cells(start_row=h, start_column=1, end_row=h, end_column=note_col)
    cp.cell(kn, h, 1, SECTION, bold=True, fill="F2F2F2")
    key_rows = []
    for j, m in enumerate(MEASURES):
        r = h + 1 + j
        pct = m in PCT
        cp.cell(kn, r, 1, m)
        by_well = {}
        for kind, g, lab, c in plan:
            if kind == "well":
                v = rows[lab][1][m] if lab in rows else np.nan
                if lab in rows and m == MEASURES[4] and rows[lab][1][MEASURES[3]] == 0:
                    by_well[lab] = ("no clumps", "na")
                    cp.cell(kn, r, c, "no clumps", align="center", color="808080")
                elif np.isfinite(v):
                    v = round(v / 100, 4) if pct else round(v, 1)
                    by_well[lab] = (v, "pct" if pct else "num")
                    cp.cell(kn, r, c, v, fmt="0%" if pct else "0.#", align="right")
                else:
                    by_well[lab] = ("n/a", "na")
                    cp.cell(kn, r, c, "n/a", align="center", color="808080")
            else:
                cols = [wcol[w] for w in gw[g]]
                rng = f"{L(min(cols))}{r}:{L(max(cols))}{r}"
                fn = "AVERAGE" if kind == "mean" else "STDEV"
                cp.cell(kn, r, c, f'=IFERROR({fn}({rng}),"")', fmt="0.0%" if pct else "0.#",
                        italic=True, fill=fills[g], align="right")
        cp.cell(kn, r, note_col, MEANING[m])
        key_rows.append((m, r, pct, by_well))
    cp.cell(kn, kn.max_row + 1, 1,
            f"Clumping rows: added {datetime.now():%Y-%m-%d} by tools/clumping.py from each recording's average "
            "picture (see Notes). A well filmed in several places pools their pixels. n/a = no usable picture "
            f"(fewer than {min_cells} cells were found there: well edge, empty or blurry field).",
            italic=True, border=False)

    # ---- Statistics: same t-tests, own family, plus the crowding-corrected headline
    ga, gb = gnames[:2]
    st = wb["Statistics"]
    last = end_of_block(st, 1)
    shift_down(st, last + 1, 2 + len(MEASURES))
    h = last + 1
    st.merge_cells(start_row=h, start_column=1, end_row=h, end_column=14)
    cp.cell(st, h, 1, SECTION + " - tested as their own family: the Bonferroni column here multiplies "
                               "by the number of clumping rows tested", bold=True, fill="F2F2F2")
    tests, tested = {}, []

    def srange(g, krow):
        cols = [wcol[w] for w in gw[g]]
        return f"'Key Numbers'!{L(min(cols))}{krow}:{L(max(cols))}{krow}"
    for j, (m, krow, pct, by_well) in enumerate(key_rows):
        r = h + 1 + j
        fmt = "0.0%" if pct else "0.#"
        cp.cell(st, r, 1, m)
        ra, rb = srange(ga, krow), srange(gb, krow)
        for c, f in ((2, f"AVERAGE({ra})"), (3, f"STDEV({ra})"), (4, f"COUNT({ra})"),
                     (5, f"AVERAGE({rb})"), (6, f"STDEV({rb})"), (7, f"COUNT({rb})")):
            cp.cell(st, r, c, f'=IFERROR({f},"")', fmt="0" if c in (4, 7) else fmt, align="right")
        cp.cell(st, r, 8, f'=IFERROR(E{r}-B{r},"")', fmt=fmt, align="right")
        a, b = cp.numeric(by_well, gw[ga]), cp.numeric(by_well, gw[gb])
        res = cp.welch(a, b)
        if res is None:
            why = (f"not tested: needs >= {cp.MIN_N_TEST} wells with a value in each group "
                   f"({ga} {len(a)}, {gb} {len(b)})" if min(len(a), len(b)) < cp.MIN_N_TEST
                   else "not tested: no variation within either group")
            tests[m] = why
            for c in range(9, 14):
                cp.cell(st, r, c, "")
            cp.cell(st, r, 14, why, italic=True, color="808080")
            continue
        tests[m] = res
        tested.append(r)
        cp.cell(st, r, 9, f"=(B{r}-E{r})/SQRT(C{r}^2/D{r}+F{r}^2/G{r})", fmt="0.00", align="right")
        cp.cell(st, r, 10, f"=(C{r}^2/D{r}+F{r}^2/G{r})^2/((C{r}^2/D{r})^2/(D{r}-1)"
                           f"+(F{r}^2/G{r})^2/(G{r}-1))", fmt="0.0", align="right")
        cp.cell(st, r, 11, f"=TTEST({ra},{rb},2,3)", fmt="0.0000", align="right")
        cp.cell(st, r, 12, f'=IF(K{r}<0.001,"***",IF(K{r}<0.01,"**",IF(K{r}<0.05,"*","ns")))',
                align="center", bold=True)
        cp.cell(st, r, 14, "")
    for r in tested:
        cp.cell(st, r, 13, f"=MIN(1,K{r}*{len(tested)})", fmt="0.0000", align="right")
    r = h + 1 + len(MEASURES)
    cp.cell(st, r, 1, "Clumped (%), corrected for how crowded the field is")
    cd = corrected_difference(rows, gw, ga, gb, cp.MIN_N_TEST)
    for c in range(2, 14):
        cp.cell(st, r, c, "")
    if cd is None:
        cp.cell(st, r, 14, f"not tested: needs >= {cp.MIN_N_TEST} wells in each group", italic=True,
                color="808080")
    else:
        diff, p, n = cd
        cp.cell(st, r, 8, round(float(diff), 4), fmt="0.0%", align="right")
        cp.cell(st, r, 11, round(float(p), 4), fmt="0.0000", align="right")
        cp.cell(st, r, 12, "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "ns",
                align="center", bold=True)
        cp.cell(st, r, 14, f"Linear model (Python, {n} wells): clumped ~ group + 'Field covered by cell "
                           f"material'. Difference = {gb} - {ga} at equal crowding. Fixed value, not a "
                           "formula. Fairer than the plain row: clumping rises with crowding.",
                italic=True)

    # ---- Graphs: after the activity graphs, same look; PNGs join the workbook's graph folder
    gs = wb["Graphs"]
    n_img = len(gs._images)
    gdirs = [d for d in book.parent.glob("*_graphs") if d.is_dir() and not d.name.startswith("._")
             and len([p for p in d.glob("[0-9][0-9]_*.png")]) == n_img]
    gdir = gdirs[0] if len(gdirs) == 1 else book.parent / f"{book.stem}_graphs"
    gdir.mkdir(exist_ok=True)
    graph_files = []
    with tempfile.TemporaryDirectory() as tmp:
        pngs = cp.make_graphs(Path(tmp), "", {g: None for g in gnames[:2]}, gw, key_rows, tests)
        start = -(-n_img // 4) * 4
        top = 3 + (start // 4) * 19
        cp.cell(gs, top, 1, "Clumping (from each movie's average picture; see Notes). Same layout: each dot "
                            "is one well, bar = mean, whiskers = SD, p = Welch's t-test.", italic=True,
                border=False)
        for i, png in enumerate(pngs):
            dst = gdir / f"{n_img + i + 1:02d}_{png.name[3:]}"
            shutil.copy2(png, dst)
            graph_files.append(str(dst))
            img = XLImage(str(dst))
            img.width, img.height = 360, 360
            gs.add_image(img, f"{L(1 + (i % 4) * 6)}{top + 1 + (i // 4) * 19}")

    # ---- Quadrants (plates filmed as several places per well)
    if "Quadrants" in wb.sheetnames:
        q = wb["Quadrants"]
        c0 = q.max_column + 1
        for c, t in ((c0, "Clumped (% of cell material in clumps)"), (c0 + 1, "Used for clumping")):
            cp.cell(q, 1, c, t, bold=True, fill="D9D9D9", align="center")
            q.column_dimensions[L(c)].width = 22
        for r in range(2, q.max_row + 1):
            rid = q.cell(r, 1).value
            if rid not in rec_pct:
                continue
            v = rec_pct[rid]
            cp.cell(q, r, c0, "" if v is None else round(v / 100, 4), fmt="0%", align="right")
            cp.cell(q, r, c0 + 1, "yes" if v is not None else f"no: fewer than {min_cells} cells detected",
                    align="center")

    # ---- Notes
    nt = wb["Notes"]
    r = nt.max_row + 2
    for k, v in [
        *[(k, v) for k, v in notes],
        ("Clumping", f"Added {datetime.now():%Y-%m-%d %H:%M} by tools/clumping.py from {plate}. Not made by "
                     "compare_plate.py: remaking this workbook with compare_plate.py drops the clumping rows, so "
                     "run tools/clumping.py --into again afterwards (the app does both every time)."),
        ("Clumping: method", "Each recording's average picture is divided by its local background, so uneven "
                             "lighting is ignored. 'Cell material' = pixels brighter than background by more "
                             "than 3 x that picture's own noise. A clump = a connected area of at least "
                             "1500 um^2 where at least 30% of the pixels within ~10 um are cell material. "
                             "Headline = share of all cell material that lies inside clumps."),
        ("Clumping: settings", ", ".join(f"{k} = {v}" for k, v in SETTINGS.items())
                               + f"; pixel size (um/px) {sorted(um_seen)}"),
        ("Clumping: left out", f"Fields where fewer than {min_cells} cells were found (well edge, empty "
                               "or blurry - the picture is not a fair sample): " + (", ".join(skipped) or "none")
                               + (f". Wells with no clumping value: {', '.join(missing)}" if missing else "")),
        ("Clumping: pictures", f"{pics} - overlays/<recording>.png and all_recordings.png (red = called a "
                               "clump). Check these before trusting a surprising number."),
        ("Clumping: caveats", "Clumping rises with how crowded the field is (see the corrected row in "
                              "Statistics). Each well is one fixed field (or a few places). Tuned and checked "
                              "by eye on 10X pictures of iPSC-derived neurons; at 20X thick fibre bundles and "
                              "big single neurons get called clumps more often, so 20X numbers are rough. A "
                              "20X field is a quarter of a 10X field: do not compare across magnifications. "
                              "Changing each setting up or down moved the percentages but kept the order of "
                              "the wells."),
    ]:
        cp.cell(nt, r, 1, k, bold=True, border=False)
        cp.cell(nt, r, 2, v, border=False)
        r += 1
    wb.save(book)

    def mean_of(g, m):
        vals = [rows[w][1][m] for w in gw[g] if w in rows and np.isfinite(rows[w][1][m])]
        return clean(float(np.mean(vals))) if vals else None
    head = MEASURES[0]
    t = tests.get(head)
    return {"workbook": str(book), "groups": [ga, gb], "graphs": graph_files,
            "means": {g: {m: mean_of(g, m) for m in MEASURES} for g in (ga, gb)},
            "wells": {g: len([w for w in gw[g] if w in rows]) for g in (ga, gb)},
            "p": clean(t[2]) if isinstance(t, tuple) else None,
            "not_tested": t if isinstance(t, str) else None,
            "corrected": None if cd is None else {"difference": clean(float(cd[0]) * 100),
                                                  "p": clean(float(cd[1])), "wells": int(cd[2])},
            "missing": missing}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("plate", help="folder holding <recording>/suite2p/plane0/")
    ap.add_argument("--into", action="append", default=[],
                    help="compare_plate.py workbook to add the clumping rows to (repeatable)")
    ap.add_argument("--out-dir", default=None,
                    help="where the numbers and pictures go (default <plate>/RESULTS/clumping)")
    ap.add_argument("--um-per-px", type=float, default=None, help="only if cell_rule.json lacks it")
    ap.add_argument("--min-cells", type=int, default=MIN_CELLS,
                    help="leave out recordings where fewer cells were found (well edge, empty or blurry field)")
    ap.add_argument("--note", action="append", default=[],
                    help="KEY=TEXT, an extra line for the workbook's Notes sheet (repeatable)")
    a = ap.parse_args()
    plate = Path(a.plate).expanduser().resolve()
    books = [Path(b) for b in a.into]
    for b in books:
        if not b.exists():
            raise SystemExit(f"not found: {b}")
    if not recordings_of(plate):
        raise SystemExit(f"no <recording>/suite2p/plane0/ops.npy under {plate}")
    out_dir = Path(a.out_dir) if a.out_dir else plate / "RESULTS" / "clumping"
    summary, by_unit = measure_folder(plate, out_dir, a.min_cells, a.um_per_px)
    rows = {u: (None, vals, len(raws)) for u, (raws, vals) in by_unit.items()}
    rec_pct = {rid: (r["values"][MEASURES[0]] if r["used"] else None)
               for rid, r in summary["recordings"].items() if r.get("values")}
    notes = [tuple(n.split("=", 1)) for n in a.note if "=" in n]
    for b in books:
        res = add_to_workbook(b, plate, rows, rec_pct, summary["left_out"], summary["pixel_sizes"],
                              out_dir, a.min_cells, notes)
        print(f"Added clumping to {b}")
        print("CLUMPING_JSON " + json.dumps(res))


if __name__ == "__main__":
    main()

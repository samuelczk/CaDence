#!/usr/bin/env python
"""Comparisons where every sample is matched with a partner.

Two questions, one method:

  plates   "Is the difference between my groups the same on every plate?"
           Several plates (repeat experiments) with the same groups. A plate counts ONCE:
           a group's number on a plate is the mean of its wells there. Group A of a plate
           is paired with group B of the same plate.

  change   "What changed between two movies of the same wells?"
           A folder filmed before and a folder filmed after (a drug, a medium change, a
           later day). A well is paired with itself: change = after - before. With more
           than two folders (a series of days) every time point is drawn and listed, and
           the test is the first time point against the last.

Per-well numbers are read exactly as tools/compare_plate.py reads them (its own pooling of
a well's quadrants, pool_well, is imported), plus the clumping numbers the app keeps in
RESULTS/clumping/clumping.json. The test is a paired t-test, two-tailed, run only when
there are at least 3 pairs; with fewer, only the direction of each pair is reported.

    python tools/paired_compare.py <spec.json>       (analysis environment)

The spec is written by the app (app/engine.py: across(), change()). Output, in the spec's
"out" folder: one workbook, graphs/NN_*.png, figures.json (for tools/figures.py slides),
and a last printed line  PAIRED_JSON {...}.
"""
from __future__ import annotations

import itertools
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import figures  # noqa: E402

MIN_PAIRS = 3
NOT_TESTED = {"...as a p-value"}         # a p-value is not a quantity to average
FONT = "Arial"


class PairedProblem(Exception):
    """Something the person can understand and fix."""


def clean(v, digits=6):
    if v is None:
        return None
    v = float(v)
    return None if v != v or v in (float("inf"), float("-inf")) else round(v, digits)


# ── Per-well numbers of one folder ──────────────────────────────────────────
def well_values(folder, min_active: int = 5) -> dict:
    """{"wells": [..], "rows": [{"measure", "pct", "values": {well: number or None}}]}.

    The same numbers a plate comparison workbook's "Key Numbers" sheet holds (percentages
    in percent). Keep in step with tools/compare_plate.py main()."""
    import pandas as pd
    import compare_plate as cp
    folder = Path(folder)
    pname = folder.name
    books = {}
    for wb in sorted(folder.glob("*/suite2p/plane0/*_metrics.xlsx")):
        rid = wb.parent.parent.parent.name
        if wb.name in (f"{pname}_{rid}_metrics.xlsx", f"{rid}_metrics.xlsx"):
            books[rid] = wb
    if not books:
        raise PairedProblem(f"No analyzed recordings were found in {folder}.")
    multi = any(cp.POS_RE.match(r) for r in books)
    well_of = (lambda rid: cp.POS_RE.match(rid).group(1) if cp.POS_RE.match(rid) else rid)
    sheets = {rid: pd.read_excel(books[rid], sheet_name=None) for rid in books}
    wells = sorted({well_of(r) for r in books}, key=lambda w: (w[1:], w[0]))
    key = {}
    if multi:
        all_pos = sorted(d.name for d in folder.iterdir() if d.is_dir() and cp.POS_RE.match(d.name))
        for w in wells:
            mine = [r for r in sorted(books) if well_of(r) == w]
            total = len([p for p in all_pos if well_of(p) == w])
            key[w] = cp.pool_well(mine, sheets, total, min_active)[0]
        mins = {cp.parse_value(dict(zip(sheets[r]["Key Numbers"]["Measure"], sheets[r]["Key Numbers"]["Value"]))
                               .get("Recording length (min)"))[0] for r in books}
        mins = {round(m, 1) if isinstance(m, float) else None for m in mins}
        movie = f"{next(iter(mins)):g}-min " if len(mins) == 1 and None not in mins else ""
        for w in wells:
            key[w]["Measure"] = key[w]["Measure"].replace(
                "Network bursts (per 3-min quadrant)", f"Network bursts (per {movie}quadrant)")
    else:
        for w in wells:
            key[w] = sheets[w]["Key Numbers"]
    ref = key[wells[0]]
    measures = list(ref["Measure"])
    for w in wells[1:]:
        if list(key[w]["Measure"]) != measures:
            raise PairedProblem(f"In {pname}, {w} and {wells[0]} were analyzed with different "
                                "versions of the program. Analyze the folder again.")
    rows = []
    for mi, m in enumerate(measures):
        if m in cp.SKIP_MEASURES:
            continue
        vals = [cp.parse_value(key[w].loc[mi, "Value"]) for w in wells]
        if m == "Cells that belong to a team":
            teams = measures.index("Cell teams (assemblies)")
            vals = [("n/a", "na") if cp.parse_value(key[w].loc[teams, "Value"])[1] == "text" else v
                    for w, v in zip(wells, vals)]
        kinds = {k for _, k in vals}
        if not kinds & {"num", "pct"}:
            continue
        pct = "pct" in kinds
        rows.append({"measure": m, "pct": pct,
                     "values": {w: (clean(v * 100 if pct else v) if k in ("num", "pct") else None)
                                for w, (v, k) in zip(wells, vals)}})
    try:
        clump = json.loads((folder / "RESULTS" / "clumping" / "clumping.json").read_text(encoding="utf-8"))
    except Exception:
        clump = None
    if clump:
        pcts = set(clump.get("percent_measures") or [])
        for m in clump.get("measures") or []:
            # rounded as tools/clumping.py rounds them into a comparison workbook
            values = {w: clean((clump["units"].get(w) or {}).get("values", {}).get(m)) for w in wells}
            values = {w: (None if v is None else round(v, 2 if m in pcts else 1)) for w, v in values.items()}
            if any(v is not None for v in values.values()):
                rows.append({"measure": m, "pct": m in pcts, "values": values})
    return {"wells": wells, "rows": rows, "clumping": bool(clump)}


# ── The statistics ──────────────────────────────────────────────────────────
def paired(a: list, b: list) -> dict:
    """a[i] and b[i] belong together. Difference = b - a."""
    from scipy import stats
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    n = len(d)
    out = {"n": n, "mean_a": clean(a.mean()) if n else None, "mean_b": clean(b.mean()) if n else None,
           "diff": clean(d.mean()) if n else None, "sd": clean(d.std(ddof=1)) if n > 1 else None,
           "up": int((d > 0).sum()), "down": int((d < 0).sum()), "p": None, "t": None, "why": None}
    if n < MIN_PAIRS:
        out["why"] = f"not tested: needs at least {MIN_PAIRS} pairs (there {'is' if n == 1 else 'are'} {n})"
    elif not d.std(ddof=1) > 1e-9 * max(1.0, float(np.abs(np.concatenate([a, b])).max())):
        out["why"] = "not tested: the difference is exactly the same in every pair"
    else:
        res = stats.ttest_rel(b, a)
        out["t"], out["p"] = clean(res.statistic, 4), clean(res.pvalue, 8)
    return out


def mean_of(values: list):
    v = figures.finite(values)
    return (float(np.mean(v)), len(v)) if v else (None, 0)


# ── Workbook helpers ────────────────────────────────────────────────────────
def _sheet(book, title, widths):
    from openpyxl.utils import get_column_letter
    ws = book.create_sheet(title)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    return ws


def _put(ws, r, c, v=None, bold=False, fill=None, fmt=None, italic=False, color=None, wrap=False):
    from openpyxl.styles import Alignment, Font, PatternFill
    x = ws.cell(row=r, column=c)
    if v is not None:
        x.value = v
    x.font = Font(name=FONT, bold=bold, italic=italic, color=color)
    if fill:
        x.fill = PatternFill("solid", fgColor=fill)
    if fmt:
        x.number_format = fmt
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical="top")
    return x


def _head(ws, labels, row=1):
    for c, t in enumerate(labels, 1):
        _put(ws, row, c, t, bold=True, fill="D9D9D9")
    ws.freeze_panes = ws.cell(row=row + 1, column=2)


def _num(pct):
    return "0.0" if pct else "0.####"


def _sig(p):
    return "" if p is None else figures.stars(p)


def _notes(book, lines):
    ws = _sheet(book, "Notes", [30, 130])
    for r, (k, v) in enumerate(lines, 1):
        _put(ws, r, 1, k, bold=True)
        _put(ws, r, 2, v, wrap=True)


def _finish(book, out: Path, name: str, figs: list, result: dict) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    del book["Sheet"]
    xlsx = out / f"{name}.xlsx"
    book.save(xlsx)
    files = figures.save_small(figs, out / "graphs")
    (out / "figures.json").write_text(json.dumps({"figures": figs}, indent=1), encoding="utf-8")
    result.update(workbook=str(xlsx), folder=str(out), figures=str(out / "figures.json"),
                  graphs=[{"measure": f["title"], "file": str(p)} for f, p in zip(figs, files)],
                  made=datetime.now().strftime("%Y-%m-%d %H:%M"))
    return result


# ── Several plates: a plate counts once ─────────────────────────────────────
def across_plates(spec: dict) -> dict:
    from openpyxl import Workbook
    groups = list(spec["groups"])
    plates = spec["plates"]
    if len(plates) < 2:
        raise PairedProblem("Choose at least two plates.")
    tables = {}
    for p in plates:
        tables[p["name"]] = well_values(p["folder"])
    names = [p["name"] for p in plates]
    order = [r["measure"] for r in tables[names[0]]["rows"]]
    for n in names[1:]:
        order += [r["measure"] for r in tables[n]["rows"] if r["measure"] not in order]
    by_plate = {n: {r["measure"]: r for r in tables[n]["rows"]} for n in names}
    pairs = list(itertools.combinations(groups, 2))
    rows, figs = [], []
    for m in order:
        have = [n for n in names if m in by_plate[n]]
        pct = any(by_plate[n][m]["pct"] for n in have)
        means, counts = {}, {}
        for p in plates:
            n = p["name"]
            means[n], counts[n] = {}, {}
            for g in groups:
                wells = p["groups"].get(g) or []
                vals = [by_plate[n][m]["values"].get(w) for w in wells] if n in have else []
                means[n][g], counts[n][g] = mean_of(vals)
                means[n][g] = clean(means[n][g])
        tests = []
        for a, b in pairs:
            both = [n for n in names if means[n][a] is not None and means[n][b] is not None]
            st = paired([means[n][a] for n in both], [means[n][b] for n in both])
            if m in NOT_TESTED:
                st.update(p=None, t=None, why="not tested: this row is itself a p-value")
            tests.append({"a": a, "b": b, "plates": both, **st})
        if not any(t["n"] for t in tests):
            continue
        rows.append({"measure": m, "pct": pct, "means": means, "wells": counts, "pairs": tests})
        if m in NOT_TESTED:
            continue
        first = tests[0]
        figs.append({"kind": "paired", "title": m, "pct": pct, "categories": groups, "legend": "lines",
                     "clusters": [{"name": None, "colour": None, "p": first["p"] if len(groups) == 2 else None,
                                   "why": first["why"] if len(groups) == 2 else None,
                                   "lines": [{"label": n, "values": [means[n][g] for g in groups]}
                                             for n in names if any(means[n][g] is not None for g in groups)]}],
                     "note": None})
    if not rows:
        raise PairedProblem("No measure has a value for two groups on the same plate.")

    book = Workbook()
    ws = _sheet(book, "Summary", [44, 12, 12, 9, 13, 13, 16, 14, 12, 12, 10, 12, 16, 60])
    _head(ws, ["Measure", "Group A", "Group B", "Plates", "A mean", "B mean", "Difference (B - A)",
               "SD of differences", "B higher on", "B lower on", "t", "p (two-tailed)",
               "Significant?", "p x number of tests (Bonferroni)", "Note"])
    ws.column_dimensions["O"].width = 60
    n_tests = sum(1 for r in rows for t in r["pairs"] if t["p"] is not None)
    r = 2
    for row in rows:
        for t in row["pairs"]:
            f = _num(row["pct"])
            _put(ws, r, 1, row["measure"] + (" (%)" if row["pct"] and "%" not in row["measure"] else ""))
            _put(ws, r, 2, t["a"]); _put(ws, r, 3, t["b"]); _put(ws, r, 4, t["n"], fmt="0")
            _put(ws, r, 5, t["mean_a"], fmt=f); _put(ws, r, 6, t["mean_b"], fmt=f)
            _put(ws, r, 7, t["diff"], fmt=f); _put(ws, r, 8, t["sd"], fmt=f)
            _put(ws, r, 9, f"{t['up']} of {t['n']}"); _put(ws, r, 10, f"{t['down']} of {t['n']}")
            _put(ws, r, 11, t["t"], fmt="0.00"); _put(ws, r, 12, t["p"], fmt="0.0000")
            _put(ws, r, 13, _sig(t["p"]), bold=True)
            _put(ws, r, 14, None if t["p"] is None else min(1.0, t["p"] * n_tests), fmt="0.0000")
            _put(ws, r, 15, t["why"] or "", italic=True, color="808080")
            r += 1
    ws2 = _sheet(book, "Per plate", [44, 30] + [14] * (2 * len(groups)))
    _head(ws2, ["Measure", "Plate"] + [f"{g} mean" for g in groups] + [f"{g} wells" for g in groups])
    r = 2
    for row in rows:
        for n in names:
            _put(ws2, r, 1, row["measure"]); _put(ws2, r, 2, n)
            for i, g in enumerate(groups):
                _put(ws2, r, 3 + i, row["means"][n][g], fmt=_num(row["pct"]))
                _put(ws2, r, 3 + len(groups) + i, row["wells"][n][g], fmt="0")
            r += 1
    lines = [
        ("Made", f"{datetime.now():%Y-%m-%d %H:%M} by tools/paired_compare.py"),
        ("Compared by", spec.get("by", "") + (f", only where {spec['only']}" if spec.get("only") else "")),
        ("What counts as one sample", "A PLATE. A group's number on a plate is the mean of that group's wells on "
         "that plate (text and n/a wells are left out). Wells of one plate share a differentiation, a "
         "filming day and a microscope session, so they are not independent of each other; plates are."),
        ("Test", "Paired t-test, two-tailed, across plates: group A of a plate is paired with group B of the "
                 f"same plate. Run only with at least {MIN_PAIRS} plates that have both groups. With 3 or 4 "
                 "plates this test only detects differences that are large and point the same way on every "
                 "plate, so read 'B higher on' / 'B lower on' first."),
        ("Many tests", f"{n_tests} tests were run, and several rows measure the same thing, so some p < 0.05 "
                       "are expected by chance. The Bonferroni column is the strictest correction."),
        ("Independence", "Two plates made from the same batch or differentiation are not independent repeats. "
                         "Check the batch of each plate below."),
        ("Percentages", "Rows that are percentages are in percent (87 = 87%)."),
    ]
    for p in plates:
        lines.append((f"Plate: {p['name']}", f"{p['folder']}. " + "; ".join(
            f"{g} = {', '.join(p['groups'].get(g) or []) or 'no wells'}" for g in groups)
            + (f". {p['details']}" if p.get("details") else "")
            + (". Left out on purpose: " + "; ".join(f"{w} ({why or 'no reason given'})"
                                                     for w, why in p["left_out"].items())
               if p.get("left_out") else "")))
    _notes(book, lines)
    return _finish(book, Path(spec["out"]), spec.get("title") or "across plates", figs,
                   {"mode": "plates", "groups": groups, "plates": names, "rows": rows, "tests": n_tests})


# ── The same wells filmed two or more times ─────────────────────────────────
def change(spec: dict) -> dict:
    """Two folders (before, after) or a series of them. The test is always the first time
    point against the last one; the points in between are shown and listed."""
    from openpyxl import Workbook
    points = spec.get("points") or [{"label": "Before", **spec["before"]}, {"label": "After", **spec["after"]}]
    if len(points) < 2:
        raise PairedProblem("Choose at least two folders.")
    labels = [str(pt["label"]) for pt in points]
    first, last, series = labels[0], labels[-1], len(points) > 2
    tables = [well_values(pt["folder"]) for pt in points]
    left_out = dict(spec.get("left_out") or {})
    everywhere = [w for w in tables[-1]["wells"] if all(w in t["wells"] for t in tables[:-1])]
    common = [w for w in everywhere if w not in left_out]
    if not everywhere:
        raise PairedProblem("These folders have no well with the same name in all of them. Wells are "
                            "matched by name (B02 with B02).")
    if not common:
        raise PairedProblem("Every well these folders share is marked as left out.")
    groups = spec.get("groups") or {"All wells": common}
    groups = {g: [w for w in ws if w in common] for g, ws in groups.items()}
    groups = {g: ws for g, ws in groups.items() if ws}
    if not groups:
        raise PairedProblem("None of the wells in these groups is in every folder.")
    names = list(groups)
    by_point = [{r["measure"]: r for r in t["rows"]} for t in tables]
    rows, figs = [], []
    for r_last in tables[-1]["rows"]:
        m = r_last["measure"]
        if not all(m in bp for bp in by_point):
            continue
        pct = any(bp[m]["pct"] for bp in by_point)
        per_well = {w: [bp[m]["values"].get(w) for bp in by_point] for w in common}
        stats, clusters = [], []
        for i, g in enumerate(names):
            ok = [w for w in groups[g] if per_well[w][0] is not None and per_well[w][-1] is not None]
            st = paired([per_well[w][0] for w in ok], [per_well[w][-1] for w in ok])
            if m in NOT_TESTED:
                st.update(p=None, t=None, why="not tested: this row is itself a p-value")
            means = [clean(mean_of([per_well[w][k] for w in ok])[0]) for k in range(len(points))]
            stats.append({"group": g, "wells": ok, "means": means, **st})
            clusters.append({"name": g if len(names) > 1 else None,
                             "colour": figures.GROUP_COLOURS[i % 4], "p": st["p"], "why": st["why"],
                             "lines": [{"label": w, "values": per_well[w]} for w in ok]})
        if not any(s["n"] for s in stats):
            continue
        between = []
        for (i, a), (j, b) in itertools.combinations(enumerate(names), 2):
            da = [per_well[w][-1] - per_well[w][0] for w in stats[i]["wells"]]
            db = [per_well[w][-1] - per_well[w][0] for w in stats[j]["wells"]]
            t = None if m in NOT_TESTED else figures.welch(da, db)
            between.append({"a": a, "b": b, "p": clean(t[2], 8) if t else None,
                            "diff": clean(np.mean(db) - np.mean(da)) if da and db else None,
                            "why": None if t else (
                                f"not tested: needs at least {figures.MIN_N_TEST} wells with a change in each group"
                                if min(len(da), len(db)) < figures.MIN_N_TEST else "not tested: no variation")})
        rows.append({"measure": m, "pct": pct, "wells": per_well, "groups": stats, "between": between})
        if m not in NOT_TESTED:
            figs.append({"kind": "paired", "title": m, "pct": pct, "categories": labels,
                         "clusters": [c for c in clusters if c["lines"]], "legend": None,
                         "note": f"the test compares {first} with {last}" if series else None})
    if not rows:
        raise PairedProblem(f"No measure has a value at both {first} and {last} in the same well.")

    book = Workbook()
    ws = _sheet(book, "Summary", [44, 16, 8, 13, 13, 16, 14, 11, 11, 10, 12, 12, 16, 60])
    _head(ws, ["Measure", "Group", "Wells", f"{first} mean", f"{last} mean", f"Change ({last} - {first})",
               "SD of changes", "Went up", "Went down", "t", "p (two-tailed)", "Significant?",
               "p x number of tests (Bonferroni)", "Note"])
    n_tests = sum(1 for r in rows for s in r["groups"] if s["p"] is not None)
    r = 2
    for row in rows:
        for s in row["groups"]:
            f = _num(row["pct"])
            _put(ws, r, 1, row["measure"]); _put(ws, r, 2, s["group"]); _put(ws, r, 3, s["n"], fmt="0")
            _put(ws, r, 4, s["mean_a"], fmt=f); _put(ws, r, 5, s["mean_b"], fmt=f)
            _put(ws, r, 6, s["diff"], fmt=f); _put(ws, r, 7, s["sd"], fmt=f)
            _put(ws, r, 8, f"{s['up']} of {s['n']}"); _put(ws, r, 9, f"{s['down']} of {s['n']}")
            _put(ws, r, 10, s["t"], fmt="0.00"); _put(ws, r, 11, s["p"], fmt="0.0000")
            _put(ws, r, 12, _sig(s["p"]), bold=True)
            _put(ws, r, 13, None if s["p"] is None else min(1.0, s["p"] * n_tests), fmt="0.0000")
            _put(ws, r, 14, s["why"] or "", italic=True, color="808080")
            r += 1
    if series:
        wt = _sheet(book, "Per time point", [44, 16, 8] + [14] * len(labels))
        _head(wt, ["Measure", "Group", "Wells"] + [f"{x} mean" for x in labels])
        r = 2
        for row in rows:
            for s in row["groups"]:
                _put(wt, r, 1, row["measure"]); _put(wt, r, 2, s["group"]); _put(wt, r, 3, s["n"], fmt="0")
                for k, v in enumerate(s["means"]):
                    _put(wt, r, 4 + k, v, fmt=_num(row["pct"]))
                r += 1
    if len(names) > 1:
        wb2 = _sheet(book, "Between groups", [44, 16, 16, 22, 12, 12, 60])
        _head(wb2, ["Measure", "Group A", "Group B", "Change in B - change in A", "p (two-tailed)",
                    "Significant?", "Note"])
        r = 2
        for row in rows:
            for t in row["between"]:
                _put(wb2, r, 1, row["measure"]); _put(wb2, r, 2, t["a"]); _put(wb2, r, 3, t["b"])
                _put(wb2, r, 4, t["diff"], fmt=_num(row["pct"])); _put(wb2, r, 5, t["p"], fmt="0.0000")
                _put(wb2, r, 6, _sig(t["p"]), bold=True)
                _put(wb2, r, 7, t["why"] or "", italic=True, color="808080")
                r += 1
    ws3 = _sheet(book, "Per well", [44, 10, 16] + [13] * (len(labels) + 1))
    _head(ws3, ["Measure", "Well", "Group"] + labels + ["Change"])
    group_of = {w: g for g, ws_ in groups.items() for w in ws_}
    r = 2
    for row in rows:
        for w in common:
            if w not in group_of:
                continue
            vals = row["wells"][w]
            f = _num(row["pct"])
            _put(ws3, r, 1, row["measure"]); _put(ws3, r, 2, w); _put(ws3, r, 3, group_of[w])
            for k, v in enumerate(vals):
                _put(ws3, r, 4 + k, v, fmt=f)
            _put(ws3, r, 4 + len(vals), None if None in (vals[0], vals[-1]) else vals[-1] - vals[0], fmt=f)
            r += 1
    seen = set().union(*[set(t["wells"]) for t in tables])
    only_one = sorted(seen - set(everywhere))
    lines = [("Made", f"{datetime.now():%Y-%m-%d %H:%M} by tools/paired_compare.py")]
    lines += [(lab if not series else f"Time point {k}: {lab}", f"{pt['name']}: {pt['folder']}")
              for k, (lab, pt) in enumerate(zip(labels, points), 1)]
    lines += [
        ("Groups", (f"By {spec['by']}: " if spec.get("by") else "") +
                   "; ".join(f"{g} = {', '.join(ws_)}" for g, ws_ in groups.items())),
        ("What counts as one sample", f"A WELL, paired with itself: change = {last} - {first}. Wells are matched "
                                      f"by name. A well with no value at {first} or at {last} is left out of that row."),
        ("Left out", "Wells that are not in every folder: " + (", ".join(only_one) or "none")),
        ("Left out on purpose", "; ".join(f"{w}: {why or 'no reason given'}" for w, why in left_out.items()
                                           if w in everywhere) or "none"),
        ("Test", f"Paired t-test, two-tailed, on the wells of a group (at least {MIN_PAIRS} wells)"
                 + (f", {first} against {last}. The time points in between are listed on 'Per time point' and "
                    "drawn on the graphs but are not part of the test" if series else "")
                 + ". 'Between groups' compares the CHANGES of two groups with Welch's unpaired t-test (at least "
                 f"{figures.MIN_N_TEST} wells each): that is the test of a treatment against untreated wells."),
        ("Read with care", "Time alone changes a culture between two movies: the picture bleaches, the dish "
                           "cools or warms, the medium is disturbed, the cells grow older. A change that also "
                           "shows in untreated wells is not the treatment. Without untreated wells filmed the "
                           "same way, a change cannot be put down to the treatment."),
        ("Not the same cells", "Cells are found separately in each movie, so the movies of a well do not "
                               "hold exactly the same cells, and the view may have shifted. These are numbers "
                               "per well, not per cell."),
        ("Many tests", f"{n_tests} paired tests were run, and several rows measure the same thing, so some "
                       "p < 0.05 are expected by chance. The Bonferroni column is the strictest correction."),
        ("Percentages", "Rows that are percentages are in percent (87 = 87%); their change is in percentage points."),
    ]
    _notes(book, lines)
    return _finish(book, Path(spec["out"]), spec.get("title") or "before and after", figs,
                   {"mode": "change", "groups": names, "wells": common, "only_one": only_one, "labels": labels,
                    "rows": [{k: v for k, v in row.items() if k != "wells"} for row in rows], "tests": n_tests})


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        result = across_plates(spec) if spec.get("mode") == "plates" else change(spec)
    except PairedProblem as e:
        print(f"PAIRED_PROBLEM {e}")
        return 2
    print("PAIRED_JSON " + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

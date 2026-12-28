#!/usr/bin/env python
"""Graphs for the app: the small ones on the screens, and large ones made for slides.

One graph is described by a small dictionary (a "figure"), so the same graph can be drawn
small for the screen and large for a slide without measuring anything twice:

  dots    {"kind": "dots", "title", "pct", "groups": [{"name", "colour", "values"}],
           "p": number or None, "why": text or None}
          One dot per well, a bar at the mean, whiskers at +/- 1 SD. This is the graph
          tools/compare_plate.py draws; from_workbook() rebuilds it from a plate comparison
          workbook's "Key Numbers" sheet, with the same test (Welch, first two groups).

  paired  {"kind": "paired", "title", "pct", "categories": [..],
           "clusters": [{"name", "colour", "lines": [{"label", "values"}], "p", "why"}],
           "legend": "lines" | "clusters" | None, "note": text}
          One line per unit (a plate, or a well) joining its values, a bar at each mean.
          tools/paired_compare.py writes these.

Slides:  python tools/figures.py "<workbook.xlsx or figures.json>" --out "<folder>"
             [--pick 1,4,9] [--per-slide 1|2|3] [--transparent] [--pptx] [--paper "<folder>"]
writes 16:9 pictures (1920 x 1080) and prints SLIDES_JSON {...}. --pptx also writes a
PowerPoint file of them (python-pptx); --paper saves each graph as PDF and SVG. `--list` only lists the
graphs. (analysis environment; listing needs only openpyxl and scipy.)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

GROUP_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]      # as in compare_plate.py
LINE_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#8e5bd0", "#d0457e", "#3f9fb5",
                "#7a8a2a", "#a0644a", "#5a6474"]
INK, MUTED, GRID, SPINE = "#0b0b0b", "#52514e", "#e6e5e0", "#b0afa8"
MIN_N_TEST = 3
NOT_PLOTTED = {"...as a p-value"}
SLIDE_DPI = 144
PPTX_PIN = "1.0.2"          # python-pptx: the same pin is in both installers and install/self_test.py
PAPER_IN = 3.3              # height of one graph saved for a paper or a poster, in inches
SLIDE_IN = (1920 / SLIDE_DPI, 1080 / SLIDE_DPI)                    # exactly 1920 x 1080


def finite(values):
    return [float(v) for v in values if isinstance(v, (int, float)) and v == v]


def p_words(p) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def stars(p) -> str:
    return "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "ns"


def welch(a, b):
    """Welch's unpaired t-test as tools/compare_plate.py runs it. (t, df, p) or None."""
    import numpy as np
    from scipy import stats
    if len(a) < MIN_N_TEST or len(b) < MIN_N_TEST:
        return None
    a, b = np.asarray(a, float), np.asarray(b, float)
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    if va + vb == 0:
        return None
    import warnings
    with warnings.catch_warnings():           # nearly identical values: scipy says so on the screen
        warnings.simplefilter("ignore", RuntimeWarning)
        res = stats.ttest_ind(a, b, equal_var=False)
    df = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    return float(res.statistic), float(df), float(res.pvalue)


# ── A plate comparison workbook -> figures ──────────────────────────────────
def read_key_numbers(xlsx) -> dict:
    """The per-well table of a plate comparison workbook.

    Returns {"groups": {name: [wells]}, "rows": [{"measure", "pct", "values": {well: number
    or None}}]}; percentages are in percent (87, not 0.87)."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx)
    if "Key Numbers" not in wb.sheetnames:
        raise ValueError(f"{Path(xlsx).name} has no 'Key Numbers' sheet")
    ws = wb["Key Numbers"]
    groups, col_well, g = {}, {}, None
    for c in range(2, ws.max_column + 1):
        top, label = ws.cell(1, c).value, ws.cell(2, c).value
        m = re.match(r"^(.*?)\s+\(n = \d+ wells?\)$", str(top)) if top else None
        if m:
            g = m.group(1)
            groups[g] = []
        if label is None or g is None or str(label) == "What it means":
            continue
        if str(label) in (f"{g} mean", f"{g} sd"):
            continue
        groups[g].append(str(label))
        col_well[c] = str(label)
    rows = []
    for r in range(3, ws.max_row + 1):
        name = ws.cell(r, 1).value
        if name is None:
            break                                    # the table ends at the first empty row
        cells = {w: ws.cell(r, c) for c, w in col_well.items()}
        values = {w: (float(x.value) if isinstance(x.value, (int, float)) and not isinstance(x.value, bool)
                      else None) for w, x in cells.items()}
        if not any(v is not None for v in values.values()):
            continue                                 # a heading, or a row of words
        pct = any("%" in (x.number_format or "") for x in cells.values() if x.value is not None)
        if pct:
            values = {w: (None if v is None else v * 100) for w, v in values.items()}
        rows.append({"measure": str(name), "pct": pct, "values": values})
    wb.close()
    return {"groups": groups, "rows": rows}


def from_workbook(xlsx) -> list[dict]:
    """One dots figure per row tools/compare_plate.py would have drawn."""
    table = read_key_numbers(xlsx)
    names = list(table["groups"])
    out = []
    for row in table["rows"]:
        if row["measure"] in NOT_PLOTTED:
            continue
        vals = {g: finite(row["values"].get(w) for w in table["groups"][g]) for g in names}
        if len(names) < 2 or min(len(vals[g]) for g in names[:2]) == 0:
            continue
        test = welch(vals[names[0]], vals[names[1]])
        why = None
        if test is None:
            why = (f"not tested: fewer than {MIN_N_TEST} wells in a group"
                   if min(len(vals[names[0]]), len(vals[names[1]])) < MIN_N_TEST
                   else "not tested: no variation within either group")
        out.append({"kind": "dots", "title": row["measure"], "pct": row["pct"],
                    "groups": [{"name": g, "colour": GROUP_COLOURS[i % len(GROUP_COLOURS)],
                                "values": vals[g]} for i, g in enumerate(names)],
                    "p": test[2] if test else None, "why": why})
    return out


def load_figures(source) -> list[dict]:
    source = Path(source)
    if source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8"))
        return list(data["figures"] if isinstance(data, dict) else data)
    return from_workbook(source)


# ── Drawing ─────────────────────────────────────────────────────────────────
def _style(ax, k):
    ax.grid(axis="y", color=GRID, linewidth=0.8 * k)
    ax.set_axisbelow(True)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(SPINE)
        ax.spines[sp].set_linewidth(0.8 * k)
    ax.tick_params(colors=MUTED, width=0.8 * k, length=3.5 * k, labelsize=10 * k)


def _bracket(ax, x0, x1, top, p, k):
    lo, hi = ax.get_ylim()
    span = hi - lo
    y = top + 0.06 * span
    ax.plot([x0, x0, x1, x1], [y - 0.02 * span, y, y, y - 0.02 * span], color=INK, lw=1 * k)
    ax.text((x0 + x1) / 2, y + 0.015 * span, f"{stars(p)}  ({p_words(p)})", ha="center",
            va="bottom", fontsize=9 * k, color=INK)
    ax.set_ylim(lo, max(hi, y + 0.16 * span))


def draw_dots(ax, fig, k=1.0):
    import numpy as np
    tops = []
    groups = fig["groups"]
    for x, g in enumerate(groups):
        vals = np.asarray(finite(g["values"]), float)
        if not len(vals):
            continue
        order = np.argsort(np.argsort(vals))
        off = (order / max(len(vals) - 1, 1) - 0.5) * 0.28 if len(vals) > 1 else np.zeros(1)
        ax.scatter(x + off, vals, s=34 * k * k, color=g.get("colour") or GROUP_COLOURS[x % 4],
                   edgecolor="white", linewidth=1.2 * k, zorder=3)
        mu = vals.mean()
        sd = vals.std(ddof=1) if len(vals) > 1 else 0
        ax.hlines(mu, x - 0.26, x + 0.26, color=INK, linewidth=2 * k, zorder=4)
        if len(vals) > 1:
            ax.vlines(x, mu - sd, mu + sd, color=INK, linewidth=1.2 * k, zorder=4)
            ax.hlines([mu - sd, mu + sd], x - 0.08, x + 0.08, color=INK, linewidth=1.2 * k, zorder=4)
        if x < 2:
            tops.append(max(vals.max(), mu + sd))
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([f"{g['name']}\n(n = {len(finite(g['values']))})" for g in groups])
    ax.set_xlim(-0.6, len(groups) - 0.4)
    ax.set_ylabel("%" if fig.get("pct") else "", color=MUTED, fontsize=10 * k)
    _style(ax, k)
    if fig.get("p") is not None and len(tops) == 2:
        _bracket(ax, 0, 1, max(tops), fig["p"], k)
    elif fig.get("why"):
        ax.set_xlabel(fig["why"], fontsize=8.5 * k, color=MUTED, style="italic")


def _fit_ticks(ax, labels, size) -> float:
    """Make the names under the x axis fit next to each other: smaller first, slanted when
    that is not enough. Returns how far down the slanted names reach, as a fraction of the
    graph's height (0 when they are level)."""
    import math
    f = ax.figure
    pos = ax.get_position()
    x0, x1 = ax.get_xlim()
    slot = pos.width * f.get_figwidth() / (x1 - x0)               # inches from one name to the next
    wide = lambda sz: 0.58 * max(len(str(x)) for x in labels) * sz / 72
    if wide(size) <= 0.92 * slot:
        return 0.0
    shrink = 0.92 * slot / wide(size)
    if shrink >= 0.6:
        ax.tick_params(axis="x", labelsize=size * shrink)
        return 0.0
    small = min(size * 0.7, slot * 72 / 1.6)                      # slanted names need about 1.6 letter heights each
    ax.tick_params(axis="x", labelsize=small)
    for t in ax.get_xticklabels():
        t.set_rotation(40)
        t.set_ha("right")
        t.set_rotation_mode("anchor")
    return wide(small) * math.sin(math.radians(40)) / (pos.height * f.get_figheight())


def draw_paired(ax, fig, k=1.0, legend=True):
    import numpy as np
    cats = fig["categories"]
    clusters = fig["clusters"]
    step = len(cats) + 0.7
    ticks, labels, n_line, names = [], [], 0, []
    for ci, cl in enumerate(clusters):
        x0 = ci * step
        xs = np.arange(len(cats)) + x0
        cols = [[] for _ in cats]
        for line in cl["lines"]:
            v = [np.nan if x is None else float(x) for x in line["values"]]
            colour = cl.get("colour") or LINE_COLOURS[n_line % len(LINE_COLOURS)]
            ax.plot(xs, v, "-o", color=colour, linewidth=1.4 * k, markersize=5.5 * k,
                    markeredgecolor="white", markeredgewidth=1.0 * k, alpha=0.9, zorder=3,
                    label=line.get("label") if fig.get("legend") == "lines" else None)
            n_line += 1
            for j, x in enumerate(v):
                if x == x:
                    cols[j].append(x)
        tops = []
        for j, col in enumerate(cols):
            if col:
                ax.hlines(np.mean(col), xs[j] - 0.22, xs[j] + 0.22, color=INK, linewidth=2 * k, zorder=4)
                tops.append(max(col))
        many = len(clusters) > 1
        for j, c in enumerate(cats):
            ticks.append(xs[j])
            labels.append(c if not many else f"{c}")
        if many and cl.get("name"):
            names.append(ax.text(xs.mean(), -0.19 if len(cats) < 3 else -0.22, f"{cl['name']} (n = {len(cl['lines'])})",
                                 transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=9.5 * k,
                                 color=cl.get("colour") or INK, fontweight="bold"))
        cl["_top"] = max(tops) if tops else None
        cl["_x"] = (xs[0], xs[-1])
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels)
    ax.set_xlim(-0.6, (len(clusters) - 1) * step + len(cats) - 0.4)
    ax.set_ylabel("%" if fig.get("pct") else "", color=MUTED, fontsize=10 * k)
    _style(ax, k)
    drop = _fit_ticks(ax, labels, 10 * k)
    for t in names:                          # the group names go below slanted time-point names
        if drop:
            t.set_y(-(0.1 + drop))
    for cl in clusters:
        if cl.get("p") is not None and cl["_top"] is not None and len(cats) >= 2:
            _bracket(ax, cl["_x"][0], cl["_x"][1], cl["_top"], cl["p"], k)
    for cl in clusters:
        cl.pop("_top", None)
        cl.pop("_x", None)
    note = fig.get("note") or next((c.get("why") for c in clusters if c.get("why")), None)
    if note and len(clusters) == 1:
        ax.set_xlabel(note, fontsize=8.5 * k, color=MUTED, style="italic")
    if legend and fig.get("legend") == "lines" and n_line <= 10:
        ax.legend(fontsize=8 * k, frameon=False, loc="upper left", bbox_to_anchor=(1.0, 1.0),
                  handlelength=1.4, borderaxespad=0.2, labelcolor=MUTED)


def draw(ax, fig, k=1.0, legend=True):
    if fig.get("kind") == "paired":
        draw_paired(ax, fig, k, legend)
    else:
        draw_dots(ax, fig, k)
    ax.set_title(fig["title"], fontsize=10.5 * k, color=INK, loc="left", wrap=True)


def _pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "Arial", "font.size": 10})
    return plt


def safe(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")[:50] or "graph"


def width_of(fig, legend=True) -> float:
    """How wide a graph wants to be, in 'columns' (a two-group dot plot is 1)."""
    if fig.get("kind") != "paired":
        return 1.0 + 0.35 * max(0, len(fig["groups"]) - 2)
    n = len(fig["clusters"]) * (len(fig["categories"]) + 0.7)
    return max(1.0, 0.36 * n + 0.25) + (0.45 if legend and fig.get("legend") == "lines" else 0)


def line_names(figs: list[dict]) -> dict:
    """Name -> colour of every named line in these graphs, as draw_paired colours them."""
    seen = {}
    for g in figs:
        if g.get("kind") != "paired" or g.get("legend") != "lines":
            continue
        n = 0
        for cl in g["clusters"]:
            for line in cl["lines"]:
                colour = cl.get("colour") or LINE_COLOURS[n % len(LINE_COLOURS)]
                n += 1
                if line.get("label"):
                    seen.setdefault(str(line["label"]), colour)
    return seen


def short(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def save_small(figs: list[dict], out_dir: Path) -> list[Path]:
    """The graphs as the screens show them (3.6 in high, like compare_plate.py's)."""
    plt = _pyplot()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("[0-9]*.png"):
        old.unlink(missing_ok=True)
    files = []
    for i, fig in enumerate(figs, 1):
        f, ax = plt.subplots(figsize=(3.6 * width_of(fig), 3.6), dpi=200)
        draw(ax, fig)
        f.tight_layout()
        path = out_dir / f"{i:02d}_{safe(fig['title'])}.png"
        f.savefig(path, facecolor="white")
        plt.close(f)
        files.append(path)
    return files


SLIDE_K = {1: 2.3, 2: 2.0, 3: 1.6}         # how much bigger than on the screen everything is drawn
SLIDE_LEFT, SLIDE_HEAD_Y = 0.09, 0.93      # where the heading sits, as fractions of the slide


def save_paper(figs: list[dict], out_dir: Path) -> list[Path]:
    """Every graph on its own as PDF and as SVG: sharp at any size, and the text stays text
    that a drawing program can edit."""
    plt = _pyplot()
    import matplotlib as mpl
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("[0-9]*.pdf"), *out_dir.glob("[0-9]*.svg")]:
        old.unlink(missing_ok=True)
    files = []
    with mpl.rc_context({"pdf.fonttype": 42, "svg.fonttype": "none"}):
        for i, fig in enumerate(figs, 1):
            f, ax = plt.subplots(figsize=(PAPER_IN * width_of(fig), PAPER_IN))
            draw(ax, fig)
            f.tight_layout()
            for ext in ("pdf", "svg"):
                path = out_dir / f"{i:02d}_{safe(fig['title'])}.{ext}"
                f.savefig(path, facecolor="white")
                files.append(path)
            plt.close(f)
    return files


def _stat_words(fig) -> str:
    """What the test of one graph said, for a slide's notes."""
    if fig.get("kind") != "paired":
        parts = [f"{g['name']}: n = {len(finite(g['values']))}" for g in fig["groups"]]
        test = p_words(fig["p"]) if fig.get("p") is not None else (fig.get("why") or "not tested")
        return f"{fig['title']}. {'; '.join(parts)}. {test}."
    parts = []
    for cl in fig["clusters"]:
        test = p_words(cl["p"]) if cl.get("p") is not None else (cl.get("why") or "not tested")
        parts.append((f"{cl['name']}: " if cl.get("name") else "") + f"n = {len(cl['lines'])}, {test}")
    return f"{fig['title']} ({' -> '.join(fig['categories'])}). {'; '.join(parts)}." + (
        f" Note: {fig['note']}." if fig.get("note") else "")


def save_pptx(figs: list[dict], path: Path, per_slide: int = 1, transparent: bool = False,
              heading: str = "") -> Path:
    """A PowerPoint file with one slide per picture. The heading is text that can be edited;
    each slide's notes say what its graphs tested. Needs the python-pptx package."""
    import tempfile
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches, Pt
    per_slide = max(1, min(3, int(per_slide)))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pngs = save_slides(figs, Path(tmp), per_slide, transparent, heading, draw_heading=False)
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(SLIDE_IN[0]), Inches(SLIDE_IN[1])
        for n, png in enumerate(pngs):
            slide = prs.slides.add_slide(prs.slide_layouts[6])          # the empty layout
            slide.shapes.add_picture(str(png), 0, 0, width=prs.slide_width, height=prs.slide_height)
            if heading:
                box = slide.shapes.add_textbox(Inches(SLIDE_IN[0] * SLIDE_LEFT - 0.1),
                                               Inches(SLIDE_IN[1] * (1 - SLIDE_HEAD_Y) - 0.45),
                                               Inches(SLIDE_IN[0] * 0.86), Inches(0.9))
                frame = box.text_frame
                frame.word_wrap, frame.vertical_anchor = True, MSO_ANCHOR.MIDDLE
                run = frame.paragraphs[0].add_run()
                run.text = heading
                run.font.size, run.font.bold, run.font.name = Pt(13 * SLIDE_K[per_slide]), True, "Arial"
                run.font.color.rgb = RGBColor(0x0B, 0x0B, 0x0B)
            chunk = figs[n * per_slide:(n + 1) * per_slide]
            slide.notes_slide.notes_text_frame.text = "\n".join(_stat_words(g) for g in chunk)
        prs.save(str(path))
    return path


def save_slides(figs: list[dict], out_dir: Path, per_slide: int = 1, transparent: bool = False,
                heading: str = "", draw_heading: bool = True) -> list[Path]:
    """16:9 pictures, 1920 x 1080, with text large enough to read from the back of a room.
    draw_heading=False leaves the heading's place empty (a PowerPoint file puts real text there)."""
    plt = _pyplot()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("[0-9]*.png"):
        old.unlink(missing_ok=True)
    import math
    import textwrap
    from matplotlib.lines import Line2D
    per_slide = max(1, min(3, int(per_slide)))
    k = SLIDE_K[per_slide]
    px_per_pt = SLIDE_DPI / 72
    files = []
    for n, start in enumerate(range(0, len(figs), per_slide), 1):
        chunk = figs[start:start + per_slide]
        f = plt.figure(figsize=SLIDE_IN, dpi=SLIDE_DPI)
        left, right, gap = SLIDE_LEFT, 0.97, 0.085
        top = 0.80 if heading else 0.86
        # One list of the lines for the whole slide, under the graphs: beside a graph it would
        # run into the next one as soon as the names are long.
        names = line_names(chunk)
        labels = [short(x, 32) for x in names]
        size = 7.5 * k
        rows = 0
        if 0 < len(names) <= 10:
            room_chars = 1920 * (right - left) / (0.55 * size * px_per_pt)
            ncol = max(1, min(len(labels), int(room_chars // (max(map(len, labels)) + 6))))
            rows = math.ceil(len(labels) / ncol)
            if rows > 4:
                rows = 0
        bottom = 0.21 + rows * 1.7 * size * px_per_pt / 1080
        want = [width_of(g, legend=False) for g in chunk]
        room = (right - left) - gap * (len(chunk) - 1)
        unit = min(room / sum(want), 0.30)            # one "column" is at most 30% of the slide
        used = unit * sum(want) + gap * (len(chunk) - 1)
        x = left + ((right - left) - used) / 2
        for g, w in zip(chunk, want):
            ax = f.add_axes([x, bottom, unit * w, top - bottom])
            draw(ax, g, k, legend=False)
            fit = int(unit * w * 1920 / (0.43 * 10.5 * k * px_per_pt))     # letters that fit above the graph
            ax.set_title(textwrap.fill(g["title"], max(16, fit)), fontsize=10.5 * k, color=INK, loc="left")
            if ax.get_xlabel():                       # a note under the graph stays under its graph
                chars = int(unit * w * 1920 / (0.5 * 8.5 * k * px_per_pt))
                ax.set_xlabel(textwrap.fill(ax.get_xlabel(), max(20, chars)))
            x += unit * w + gap
        # Slanted names under a graph reach further down than level ones: measure, and lift
        # the graphs until nothing runs off the slide or into the list of lines.
        floor = bottom - 0.21 + 0.04
        for _ in range(2):
            f.canvas.draw()
            r = f.canvas.get_renderer()
            low = min((t.get_window_extent(r).y0 / 1080 for ax in f.axes
                       for t in [*ax.get_xticklabels(), *ax.texts, ax.xaxis.label] if t.get_text()), default=floor)
            if low >= floor:
                break
            for ax in f.axes:
                q = ax.get_position()
                ax.set_position([q.x0, q.y0 + floor - low + 0.005, q.width, q.height - (floor - low + 0.005)])
        if rows:
            handles = [Line2D([0], [0], color=c, marker="o", linewidth=1.4 * k, markersize=5.5 * k,
                              markeredgecolor="white", markeredgewidth=1.0 * k) for c in names.values()]
            f.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 0.025), ncol=ncol, frameon=False,
                     fontsize=size, labelcolor=MUTED, handlelength=1.6, columnspacing=2.0)
        if heading and draw_heading:
            f.text(left, SLIDE_HEAD_Y, heading, fontsize=13 * k, color=INK, fontweight="bold", va="center")
        name = safe(chunk[0]["title"]) if len(chunk) == 1 else f"{len(chunk)}_graphs"
        path = out_dir / f"{n:02d}_{name}.png"
        f.savefig(path, facecolor="none" if transparent else "white", transparent=transparent)
        plt.close(f)
        files.append(path)
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="A plate comparison workbook (.xlsx) or a figures.json.")
    ap.add_argument("--out", default=None, help="Folder for the slide pictures.")
    ap.add_argument("--pick", default="", help="Which graphs, counted from 1, e.g. 1,4,9. Default: all.")
    ap.add_argument("--per-slide", type=int, default=1, choices=(1, 2, 3))
    ap.add_argument("--transparent", action="store_true", help="No white background.")
    ap.add_argument("--heading", default="", help="A line of text across the top of every slide.")
    ap.add_argument("--pptx", action="store_true", help="Also write a PowerPoint file into --out.")
    ap.add_argument("--paper", default=None, metavar="FOLDER",
                    help="Also save every picked graph on its own as PDF and SVG into this folder.")
    ap.add_argument("--list", action="store_true", help="Only list the graphs.")
    a = ap.parse_args()
    figs = load_figures(a.source)
    if a.list:
        for i, g in enumerate(figs, 1):
            print(f"{i:3d}  {g['title']}")
        return 0
    if not a.out:
        ap.error("--out is needed")
    picks = [int(x) for x in a.pick.split(",") if x.strip()] or list(range(1, len(figs) + 1))
    bad = [i for i in picks if not 1 <= i <= len(figs)]
    if bad:
        sys.exit(f"There is no graph number {bad[0]} (there are {len(figs)}).")
    chosen = [figs[i - 1] for i in picks]
    files = save_slides(chosen, Path(a.out), a.per_slide, a.transparent, a.heading)
    result = {"files": [str(p) for p in files], "folder": str(a.out), "graphs": len(picks)}
    for old in Path(a.out).glob("*.pptx"):              # this folder holds only what this tool made,
        old.unlink(missing_ok=True)                     # and a file of other graphs must not linger
    if a.pptx:
        try:
            import pptx  # noqa: F401
        except ImportError:
            result["pptx_missing"] = True
        else:
            name = (safe(a.heading)[:60] or "graphs") + ".pptx"
            result["pptx"] = str(save_pptx(chosen, Path(a.out) / name, a.per_slide, a.transparent, a.heading))
    if a.paper:
        result["paper"] = [str(p) for p in save_paper(chosen, Path(a.paper))]
        result["paper_folder"] = str(a.paper)
    print("SLIDES_JSON " + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

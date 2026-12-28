"""One self-contained web page about an analyzed folder, for printing or sharing.

Written to <folder>/RESULTS/<folder>_report.html. Everything is inside the one file (the
graphs are embedded), so it can be e-mailed or printed to PDF from the browser. It only
repeats numbers the analysis already wrote; it computes nothing new.
"""
from __future__ import annotations

import base64
import html
import time
from pathlib import Path

CSS = """
body{font:14px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#1c2430;margin:32px auto;max-width:980px;padding:0 24px}
h1{font-size:26px;margin:0 0 4px} h2{font-size:18px;margin:30px 0 8px;border-bottom:1px solid #dfe3ea;padding-bottom:4px}
.sub{color:#5d6878;margin:0 0 6px} table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e6e9ef;vertical-align:top} th{color:#5d6878;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums} .warn{color:#8a5a00;font-size:12.5px}
.plate{border-collapse:separate;border-spacing:4px;width:auto} .plate td{border:0;padding:0}
.well{width:74px;height:46px;border-radius:8px;display:flex;flex-direction:column;align-items:center;justify-content:center;font-size:12px;font-weight:600}
.well small{font-weight:400;font-size:11px} .lab{color:#5d6878;text-align:center;font-size:12px;padding:0 6px!important}
.graphs{display:grid;grid-template-columns:1fr 1fr;gap:14px} .graphs figure{margin:0;border:1px solid #e6e9ef;border-radius:8px;padding:8px;break-inside:avoid}
.graphs img{width:100%} figcaption{font-weight:600;margin-bottom:4px} .chip{display:inline-block;border-radius:99px;padding:1px 9px;color:#fff;font-size:12px;margin-right:6px}
.maps{display:flex;flex-wrap:wrap;gap:8px 34px} .maps h3{font-size:14px;margin:6px 0 2px} .mini .well{width:46px;height:30px;font-size:11px}
.foot{color:#8b95a5;font-size:12px;margin-top:34px} @media print{body{margin:0;max-width:none} h2{break-after:avoid}}
"""


def e(v) -> str:
    return html.escape("" if v is None else str(v))


def short(v) -> str:
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else f"{f:.2f}"
    except (TypeError, ValueError):
        return e(v)


def shade(t: float) -> tuple[str, str]:
    """Background and text colour for a 0..1 value (light to dark blue)."""
    t = min(1.0, max(0.0, t))
    r, g, b = (int(a + (c - a) * t) for a, c in ((232, 24), (240, 78), (252, 168)))
    return f"rgb({r},{g},{b})", ("#fff" if t > 0.55 else "#1c2430")


def plate_map(recs, info) -> str:
    wells = {r["well"]: r for r in recs if r.get("well") and r["analyzed"] and not r["id"][3:]}
    if not wells:
        return ""
    rows = sorted({w[0] for w in wells})
    cols = sorted({w[1:] for w in wells})
    out = ['<table class="plate"><tr><td></td>' + "".join(f'<td class="lab">{c}</td>' for c in cols) + "</tr>"]
    for r in rows:
        out.append(f'<tr><td class="lab">{r}</td>')
        for c in cols:
            rec = wells.get(r + c)
            if not rec:
                out.append("<td></td>")
                continue
            try:
                t = float(rec["tiles"][3]["value"])
            except (TypeError, ValueError, IndexError):
                t = None
            bg, fg = shade(t) if t is not None else ("#eef0f4", "#8b95a5")
            out.append(f'<td><div class="well" style="background:{bg};color:{fg}">{r}{c}'
                       f'<small>{short(t) if t is not None else "–"}</small></div></td>')
        out.append("</tr>")
    out.append("</table><p class='sub'>Each well shows its togetherness (0 = each cell on its own, "
               "1 = all cells firing together).</p>")
    return "\n".join(out)


def layer_maps(info) -> str:
    """One small plate per label of the plate map, each well in its group's colour."""
    layers = [lay for lay in info.get("layers") or [] if lay.get("groups")]
    colours = info.get("colours") or ["#555"]
    if not layers:
        return ""
    out = ["<div class='maps'>"]
    for lay in layers:
        names = list(lay["groups"])
        where = {u: i for i, g in enumerate(names) for u in lay["groups"][g]}
        out.append(f"<div><h3>{e(lay['name'])}</h3>")
        if info.get("kind") == "wells" and info.get("rows"):
            out.append('<table class="plate mini"><tr><td></td>'
                       + "".join(f'<td class="lab">{e(c)}</td>' for c in info["cols"]) + "</tr>")
            for r in info["rows"]:
                out.append(f'<tr><td class="lab">{e(r)}</td>')
                for c in info["cols"]:
                    w = r + c
                    if w not in info.get("wells", []):
                        out.append("<td></td>")
                    elif w in where:
                        out.append(f'<td><div class="well" style="background:{e(colours[where[w] % len(colours)])};'
                                   f'color:#fff">{e(w)}</div></td>')
                    else:
                        out.append(f'<td><div class="well" style="background:#eef0f4;color:#8b95a5">{e(w)}</div></td>')
                out.append("</tr>")
            out.append("</table>")
        out.append("<p>" + " ".join(
            f"<span class='chip' style='background:{e(colours[i % len(colours)])}'>{e(g)}</span>"
            + ("" if info.get("kind") == "wells" else e(", ".join(lay["groups"][g])) + "<br>")
            for i, g in enumerate(names)) + "</p></div>")
    out.append("</div>")
    return "\n".join(out)


def picture(g) -> str:
    try:
        b64 = base64.b64encode(Path(g["file"]).read_bytes()).decode()
    except OSError:
        return ""
    return (f"<figure><figcaption>{e(g['title'])}</figcaption>"
            f"<img alt='{e(g['title'])}' src='data:image/png;base64,{b64}'></figure>")


def p_words(p) -> str:
    return "" if p is None else ("p < 0.001" if p < 0.001 else f"p = {p:.3f}")


def clump_words(c) -> str:
    """The clumping result of a comparison in one or two sentences."""
    head = "Clumped (% of cell material inside clumps)"
    a, b = c["groups"][:2]
    ma, mb = c["means"][a].get(head), c["means"][b].get(head)
    if ma is None or mb is None:
        return "<p class='sub'>Too few wells have a usable picture to compare how clumped the groups are.</p>"
    out = (f"<p>On average, {ma:.0f}% of the cells sit in clumps in <b>{e(a)}</b> and {mb:.0f}% in <b>{e(b)}</b>"
           + (f" ({p_words(c['p'])})." if c.get("p") is not None else " (not tested: fewer than 3 wells in a group).")
           + "</p>")
    k = c.get("corrected")
    if k:
        d = k["difference"]
        out += (f"<p class='sub'>Wells with more cells in view clump more, whatever the group. Compared at equal "
                f"crowding, {e(b)} is {abs(d):.0f} percentage points {'higher' if d >= 0 else 'lower'} than "
                f"{e(a)} ({p_words(k['p'])}).</p>")
    return out


def build(folder: Path, recs: list, info: dict, choices: dict, version: str, clump: dict | None = None) -> str:
    done = [r for r in recs if r["analyzed"]]
    p = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{e(folder.name)} – report</title>"
         f"<style>{CSS}</style></head><body>",
         f"<h1>{e(folder.name)}</h1>",
         f"<p class='sub'>{len(done)} of {len(recs)} recordings analyzed · report made {time.strftime('%Y-%m-%d %H:%M')}</p>",
         f"<p class='sub'>Sensor: {e(choices.get('sensor') or 'not recorded')} · cell setting: "
         f"{e(choices.get('profile') or 'not recorded')} · folder: {e(folder)}</p>"]

    about = [(words, (info.get("plate") or {}).get(k)) for k, words in info.get("plate_fields") or []]
    about = [(w, v) for w, v in about if v]
    if about:
        p.append("<p class='sub'>" + " · ".join(f"{e(w)}: {e(v)}" for w, v in about) + "</p>")

    pm = plate_map(recs, info)
    if pm:
        p += ["<h2>The plate</h2>", pm]
    lm = layer_maps(info)
    if lm:
        p += ["<h2>What is in each well</h2>" if info.get("kind") == "wells" else "<h2>The groups</h2>", lm]
    left_out = info.get("excluded") or {}
    if left_out:
        p.append("<p class='sub'><b>Left out of every comparison on purpose:</b> " + "; ".join(
            f"{e(u)} ({e(why or 'no reason given')})" for u, why in sorted(left_out.items())) + ".</p>")

    res = info.get("result")
    has_groups = any(lay.get("groups") for lay in info.get("layers") or [])
    if res and not res.get("stale"):
        only = res.get("only")
        p.append("<h2>Comparison of the groups</h2><p class='sub'>Compared by <b>"
                 + e(res.get("by") or "group") + "</b>: "
                 + ", ".join(f"{e(n)} ({c})" for n, c in zip(res["names"], res["counts"]))
                 + (f", only where {e(only['layer'])} is {e(only['value'])}" if only else "")
                 + f" · made {e(res.get('made'))}</p><div class='graphs'>")
        p += [picture(g) for g in res.get("graphs", [])]
        p.append("</div>")
        for w in res.get("warnings", []):
            p.append(f"<p class='warn'>{e(w)}</p>")
        book = Path(res["workbook"])
        where = ("the RESULTS folder" if book.parent.name == "RESULTS"
                 else f"the folder RESULTS / comparisons / {e(book.parent.name)}")
        p.append(f"<p class='sub'>Each dot is one well; the bar is the group's average. All numbers, "
                 f"with the statistics, are in {e(book.name)} in {where}.</p>")
        if res.get("clumping"):
            p.append("<h2>How clumped the cells are</h2>" + clump_words(res["clumping"]))
            if res.get("clump_graphs"):
                p.append("<div class='graphs'>" + picture(res["clump_graphs"][0]) + "</div>")
            p.append("<p class='sub'>Measured on each movie's average picture: a clump is a patch of at least "
                     "1500 µm² (about 6 to 10 cells) where the cells are packed tight. It says how the cells "
                     "sit, not how they fire.</p>")
    elif res:
        p.append("<h2>Comparison of the groups</h2><p class='sub'>The movies were analyzed again after the "
                 "last comparison. Press Compare in the app, then make this report again.</p>")
    elif has_groups:
        p.append("<h2>Comparison of the groups</h2><p class='sub'>The groups have not been compared yet. "
                 "Press Compare in the app, then make this report again.</p>")

    labels = [t["label"] for t in done[0]["tiles"]] if done else []
    crec = (clump or {}).get("recordings") or {}
    show_clump = any(c.get("used") for c in crec.values())
    p.append("<h2>Every recording</h2><table><tr><th>Recording</th>"
             + "".join(f"<th>{e(x)}</th>" for x in labels)
             + ("<th>Cells in clumps</th>" if show_clump else "") + "<th>Notes</th></tr>")
    for r in recs:
        if r["analyzed"]:
            cells = "".join(f"<td class='n'>{short(t['value'])}</td>" for t in r["tiles"])
            notes = "<br>".join(e(w) for w in r.get("warnings", []))
        else:
            cells = f"<td colspan='{max(1, len(labels))}'>not analyzed yet</td>"
            notes = e(r.get("note", ""))
        if show_clump:
            c = crec.get(r["id"]) or {}
            cells += ("<td class='n'>" + (f"{c['clumped']:.0f}%" if c.get("used") and c.get("clumped") is not None
                                           else "–") + "</td>")
        p.append(f"<tr><td><b>{e(r['id'])}</b></td>{cells}<td class='warn'>{notes}</td></tr>")
    p.append("</table>")
    p.append("<p class='sub' style='margin-top:10px'>Togetherness runs from −1 to 1: about 0 means each cell "
             "fires on its own, towards 1 means the cells fire at the same moments. A network burst is a "
             "moment when a large share of the cells fire together.</p>")
    p.append(f"<p class='foot'>Made with CaDence {e(version)}. Every number comes from the workbooks "
             "in the RESULTS folder; this page adds nothing of its own.</p></body></html>")
    return "\n".join(p)

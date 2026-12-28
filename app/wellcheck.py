"""Which recordings of a plate deserve a second look before they go into a comparison?

Plain functions on numbers the analysis already wrote; nothing is measured again and no
number is changed. Three of the four hints compare a recording with THE REST OF ITS OWN
PLATE, because there is no fixed mark that fits every microscope and every sensor:

  haze    its cells stand out from their surroundings much less than on the other wells
          (cell brightness / brightness of the ring around it): hazy or out of focus;
  few     far fewer cells than on the other wells: an edge, an empty patch, out of focus;
  small   its flashes are much smaller than on the other wells: easier to miss;
  fade    a network burst in the first seconds while the cells are getting dimmer: the
          start-of-movie fading that looks like every cell firing at 0 s. Not relative.

"Much less" = below SHARE x the plate's middle value AND more than 3 robust spreads under
it, on a plate with at least FEWEST recordings to compare with. These marks were chosen by
reasoning, not tuned on real plates (2026-12-28): a hint is a reason to look, never a
verdict, and the app leaves no well out by itself.
"""
from __future__ import annotations

import math
import statistics

FEWEST = 6                       # recordings needed before one can "stand out"
SHARE = {"haze": 0.80, "few": 0.25, "small": 0.50}
FEW_TYPICAL = 20                 # "far fewer cells" only where a usual recording has this many
FADE_BURST_S = 5.0               # a network burst this soon after the start ...
FADE_DROP = 0.10                 # ... while the cells get at least this much dimmer in 20 s
FADE_MIN_S = 90.0                # shorter movies are not judged
REASON = {"haze": "hazy or out of focus", "few": "far fewer cells than the other wells",
          "small": "much smaller flashes than the other wells"}          # ready-made words for leaving it out


def far_below(values: dict, share: float) -> dict:
    """{id: (its value, the plate's middle value)} for the ids far below the rest."""
    v = {k: float(x) for k, x in values.items() if x is not None and math.isfinite(float(x))}
    if len(v) < FEWEST:
        return {}
    mid = statistics.median(v.values())
    spread = 1.4826 * statistics.median(abs(x - mid) for x in v.values())
    if not mid > 0:
        return {}
    return {k: (x, mid) for k, x in v.items() if x < share * mid and x < mid - 3 * spread}


def judge(facts: dict) -> dict:
    """facts: {recording: {"cells", "contrast", "flash", "drop", "first_burst", "seconds"}},
    any of them None when unknown. Returns {recording: [{"kind", "words"}]}."""
    out = {rid: [] for rid in facts}
    get = lambda key: {rid: f.get(key) for rid, f in facts.items()}
    for rid, (x, mid) in far_below(get("contrast"), SHARE["haze"]).items():
        out[rid].append({"kind": "haze", "words":
            f"Its cells stand out from their surroundings less than on the other wells: {x:.2f} times as "
            f"bright as the ring around them, against {mid:.2f} typically on this plate. That is what a "
            "hazy or out-of-focus well looks like, and haze hides firing."})
    cells = get("cells")
    typical = statistics.median([c for c in cells.values() if c is not None] or [0])
    if typical >= FEW_TYPICAL:
        for rid, (x, mid) in far_below({k: c for k, c in cells.items() if c}, SHARE["few"]).items():
            out[rid].append({"kind": "few", "words":
                f"Far fewer cells than on the other wells: {x:.0f}, against {mid:.0f} typically on this "
                "plate. Often the edge of a well, an empty patch, or a picture out of focus."})
    for rid, (x, mid) in far_below(get("flash"), SHARE["small"]).items():
        out[rid].append({"kind": "small", "words":
            f"Its flashes are small: a typical one brightens a cell by {x:.2f} (as ΔF/F₀), against "
            f"{mid:.2f} on this plate. Small flashes are easier to miss, which lowers how many "
            "cells seem to fire."})
    for rid, f in facts.items():
        t, drop, secs = f.get("first_burst"), f.get("drop"), f.get("seconds")
        if t is None or drop is None or secs is None:
            continue
        if secs >= FADE_MIN_S and t <= FADE_BURST_S and drop >= FADE_DROP:
            out[rid].append({"kind": "fade", "words":
                f"A network burst {t:.0f} second{'' if round(t) == 1 else 's'} after the start, while the "
                f"cells get {drop:.0%} dimmer over the first 20 seconds. A burst right at the start of a "
                "fading movie is often not real firing. Look at the traces; to measure without the start, "
                "use \"Leave out the first seconds\" under \"Analyze my movies\"."})
    return {rid: hints for rid, hints in out.items() if hints}

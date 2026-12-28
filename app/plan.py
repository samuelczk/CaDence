"""How many plates (or wells) would a comparison need? The arithmetic behind that page.

Plain functions on numbers; numpy and scipy only. Two designs, the two the app tests with:

  plates   the same groups on several plates, one value per plate and group, tested with a
           paired t-test on the plate-by-plate differences (tools/paired_compare.py);
  wells    two groups of wells on one plate, tested with Welch's t-test
           (tools/compare_plate.py). Planned here with equal group sizes and one common spread.

"Chance of finding it" is statistical power: the share of repeats of the whole experiment in
which the test would give p below ALPHA, if the true difference and the true spread were
the ones put in. Both come from a few plates, so every answer here is a rough guide:
`cautious` repeats the count with the spread at the upper end of what those few plates allow.
"""
from __future__ import annotations

import math

ALPHA = 0.05          # a two-sided p below this counts as found
POWER = 0.80          # the chance of finding it that is planned for
MOST = 60             # no count above this is given: "more than 60"
FEWEST = 3            # the app tests from three plates, or three wells a group
CAUTION = 0.80        # how sure the upper end of the spread is (one-sided)
CURVE_TO = 20


def power(d: float, n: int, design: str = "plates", alpha: float = ALPHA) -> float:
    """Chance that a two-sided t-test finds a standardized difference `d` (difference
    divided by spread) with `n` plates, or `n` wells in each of two groups."""
    from scipy import stats
    if n < 2 or not math.isfinite(d):
        return 0.0
    df, nc = (n - 1, abs(d) * math.sqrt(n)) if design == "plates" else (2 * n - 2, abs(d) * math.sqrt(n / 2))
    crit = stats.t.ppf(1 - alpha / 2, df)
    p = float(stats.nct.sf(crit, df, nc) + stats.nct.cdf(-crit, df, nc))
    return min(1.0, max(0.0, p)) if math.isfinite(p) else 1.0     # nct gives nan when it is certain


def needed(d: float, design: str = "plates", want: float = POWER, alpha: float = ALPHA):
    """The fewest plates (or wells a group) that reach the wanted chance; None above MOST."""
    if not d:
        return None
    for n in range(FEWEST, MOST + 1):
        if power(d, n, design, alpha) >= want:
            return n
    return None


def spread_upper(sd: float, df: int, sure: float = CAUTION) -> float:
    """The spread could be this large: its one-sided upper limit, from `df` degrees of freedom."""
    from scipy import stats
    return sd * math.sqrt(df / stats.chi2.ppf(1 - sure, df)) if df >= 1 else float("inf")


def plan(diff, sd, df: int, design: str = "plates", aim=None) -> dict:
    """One measure: how many are needed to find `aim` (or, without one, the difference seen).

    diff  the difference seen (b - a); sd  the spread it is judged against (of the
    plate-by-plate differences, or of wells within a group); df  what that spread rests on."""
    out = {"diff": diff, "sd": sd, "aim": aim, "need": None, "cautious": None, "d": None,
           "curve": [], "why": None, "sd_upper": None}
    use = aim if aim else diff
    if sd is None or df < 1:
        out["why"] = ("the spread from plate to plate is not known yet: that takes two plates"
                      if design == "plates" else "the spread between wells is not known: a group has one well")
    elif not use:
        out["why"] = "no difference was seen. Type the smallest difference you would care about"
    elif not sd > 0:
        out["why"] = "there is no spread at all in these numbers, so nothing can be planned from them"
    if out["why"]:
        return out
    d = abs(use) / sd
    hi = spread_upper(sd, df)
    out.update(d=round(d, 3), sd_upper=hi, need=needed(d, design),
               cautious=needed(abs(use) / hi, design) if math.isfinite(hi) else None,
               curve=[[n, round(power(d, n, design), 4)] for n in range(2, CURVE_TO + 1)])
    return out


def pooled_sd(a: list, b: list):
    """The common spread of two groups of wells, and what it rests on."""
    import numpy as np
    a, b = np.asarray(a, float), np.asarray(b, float)
    df = len(a) + len(b) - 2
    if len(a) < 2 and len(b) < 2 or df < 1:
        return None, 0
    ss = (a.var(ddof=1) * (len(a) - 1) if len(a) > 1 else 0.0) + (b.var(ddof=1) * (len(b) - 1) if len(b) > 1 else 0.0)
    return float(math.sqrt(ss / df)), df

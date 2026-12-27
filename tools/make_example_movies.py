#!/usr/bin/env python
"""Write a small pretend plate, so a new user can try the whole program without data.

The movies are SYNTHETIC: 25 round "cells" per well that flash like jGCaMP8s. Nothing in
them is a biological result. The answer is known, so the program can be seen to find it:

    row B (B02, B03, B04)   the cells flash TOGETHER       (in sync)
    row C (C02, C03, C04)   the same cells flash ALONE     (each at its own random times)

Both rows flash equally often, so only the synchrony should differ. Each movie is 1 minute
at 10 frames per second and carries MetaMorph-style timestamps and pixel size (10X,
1.3656 um per pixel), so the program reads everything from the files, as with real ones.

    python tools/make_example_movies.py "<folder to create>"

Needs numpy and tifffile (the `gui` and `suite2p` environments have both).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

FPS = 10
SECONDS = 60
SIZE = 160                 # pixels, square
WELLS = {"B02": True, "B03": True, "B04": True, "C02": False, "C03": False, "C04": False}
EVENTS_PER_MIN = 9         # per cell, in both rows
UM_PER_PX = 1.3656
NAME = "Example_Stream_{well}_s1_FITC.tif"


def make_movie(rng, together: bool):
    """(frames, height, width) uint16 movie of 25 cells."""
    import numpy as np
    n_frames = FPS * SECONDS
    yy, xx = np.mgrid[:SIZE, :SIZE]
    t = np.arange(int(3 * FPS)) / FPS
    flash = (1 - np.exp(-(t + 0.05) / 0.05)) * np.exp(-t / 0.5)       # fast rise, slow fade
    shared = np.sort(rng.uniform(2, SECONDS - 3, EVENTS_PER_MIN))
    movie = np.full((n_frames, SIZE, SIZE), 100.0, dtype=np.float32)
    for i in range(5):
        for j in range(5):
            cy, cx = (20 + 30 * k + rng.integers(-3, 4) for k in (i, j))
            r = np.hypot(yy - cy, xx - cx)
            body = 1.0 / (1.0 + np.exp((r - 6.0) / 1.0))              # about 12 px across
            if together:      # joins 9 in 10 of the shared events, within 0.1 s
                times = shared[rng.random(shared.size) < 0.9]
                times = times + rng.normal(0, 0.05, times.size)
            else:             # just as many events, each cell at its own times
                times = rng.uniform(2, SECONDS - 3, rng.binomial(EVENTS_PER_MIN, 0.9))
            impulses = np.zeros(n_frames)
            for s in times:
                impulses[int(round(s * FPS))] += rng.uniform(0.8, 1.4)
            trace = 1.0 + np.convolve(impulses, flash)[:n_frames]
            movie += (rng.uniform(200, 300) * body)[None] * trace[:, None, None].astype(np.float32)
    movie += rng.normal(0, 8, movie.shape)
    return np.clip(movie, 0, 65535).astype(np.uint16)


def write_movie(path: Path, movie, start: datetime) -> None:
    import tifffile
    desc = ('<MetaData><PlaneInfo><prop id="Description" type="string" value="SYNTHETIC example movie, not real data"/>'
            f'<prop id="spatial-calibration-x" type="float" value="{UM_PER_PX}"/>'
            f'<prop id="spatial-calibration-y" type="float" value="{UM_PER_PX}"/>'
            '<prop id="spatial-calibration-units" type="string" value="um"/>'
            '<prop id="spatial-calibration-state" type="bool" value="on"/></PlaneInfo></MetaData>')
    tmp = path.with_name(path.name + ".part")          # never leave a half-written .tif
    with tifffile.TiffWriter(str(tmp)) as tw:
        for k, frame in enumerate(movie):
            stamp = (start + timedelta(seconds=k / FPS)).strftime("%Y%m%d %H:%M:%S.%f")[:-3]
            # "MetaSeries" is what marks the file as MetaMorph's, so its pixel size is read.
            tw.write(frame, description=desc if k == 0 else None, metadata=None,
                     software="MetaSeries" if k == 0 else False,
                     contiguous=False, extratags=[(306, 2, len(stamp) + 1, stamp, True)])
    tmp.replace(path)


def make_example(folder) -> Path:
    """Create the example plate in `folder`; movies already there are kept as they are."""
    import numpy as np
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for k, (well, together) in enumerate(WELLS.items()):
        path = folder / NAME.format(well=well)
        if not path.is_file():
            write_movie(path, make_movie(np.random.default_rng(100 + k), together),
                        datetime(2026, 1, 1, 10, 0, 0) + timedelta(minutes=2 * k))
    (folder / "READ_ME_example_movies.txt").write_text(
        "These six movies are SYNTHETIC (made by the program, not filmed).\n"
        "Row B (B02-B04): the cells flash together. Row C (C02-C04): each cell flashes on its own.\n"
        "Both rows flash equally often, so after comparing the rows only synchrony should differ.\n"
        "You can delete this folder at any time.\n", encoding="utf-8")
    return folder


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(f"Example movies written to {make_example(sys.argv[1])}")

"""A small copy of a recording's movie, for playing it in the app with the outlines on top.

The analysis keeps numbers, not the movie. This reads the raw .tif files again (they are
never changed), lines every frame up the way the cell finding did, shrinks it, and keeps
two versions of each frame as small JPEG pictures in one file:

    <plane0>/viewer_movie.bin        (about 5-20 MB; safe to delete, it is made again)

  - "as filmed":     the picture as the camera saw it
  - "changes only":  how much brighter each spot is than on average, so flashes stand out

File layout: the 8 bytes b"CNPMOV1\\n", a 4-byte little-endian length, that many bytes of
JSON (width, height, frames, seconds per frame, and `offsets`: where each picture starts
and ends in the rest of the file, two pictures per frame), then the pictures.

Nothing here feeds the analysis: it is only for looking.
"""
from __future__ import annotations

import io
import json
import struct
import threading
from pathlib import Path

VERSION = 1
MAGIC = b"CNPMOV1\n"
TARGET_PX = 400          # longest side of the small copy
MAX_FRAMES = 1200        # longer movies are shown with neighbouring frames averaged
SHOW_FPS = 10.0          # faster recordings are averaged down to about this
CHANGE_WHITE = 1.5       # "changes only": this much brighter than average is drawn white

_status: dict = {}       # plane0 -> {"done", "total", "error"}
_lock = threading.Lock()


class MovieProblem(Exception):
    pass


def movie_file(plane0: Path) -> Path:
    return plane0 / "viewer_movie.bin"


def read_header(path: Path) -> dict | None:
    try:
        with open(path, "rb") as fh:
            if fh.read(len(MAGIC)) != MAGIC:
                return None
            (n,) = struct.unpack("<I", fh.read(4))
            head = json.loads(fh.read(n))
            head["data_start"] = len(MAGIC) + 4 + n
            return head
    except Exception:
        return None


def ready(plane0: Path) -> bool:
    out = movie_file(plane0)
    if not out.is_file():
        return False
    head = read_header(out)
    try:
        return bool(head) and head.get("version") == VERSION \
            and out.stat().st_mtime >= (plane0 / "ops.npy").stat().st_mtime
    except OSError:
        return False


def sources(plane0: Path) -> list[Path]:
    """The recording's raw .tif files in filming order, found again if the folder moved."""
    import numpy as np
    names: list[str] = []
    try:
        names = list(json.loads((plane0 / "frame_trim.json").read_text()).get("raw_tifs") or [])
    except Exception:
        pass
    if not names:
        for db in (plane0 / "db.npy", plane0.parent / "db.npy"):
            try:
                names = [str(f) for f in np.load(db, allow_pickle=True).item().get("file_list") or []]
            except Exception:
                names = []
            if names:
                break
    if not names:
        raise MovieProblem("This recording does not say which movie files it was made from.")
    rec = plane0.parent.parent
    out = []
    for name in names:
        p = Path(name)
        if not p.is_file():       # the plate folder was moved or renamed since the analysis
            p = next((c for c in (rec.parent / p.name, rec / p.name) if c.is_file()), p)
        if not p.is_file():
            raise MovieProblem(f"The movie file {Path(name).name} is not reachable. If it is on an "
                               "external drive, plug the drive in and try again.")
        out.append(p)
    return out


def _frames(paths):
    import tifffile
    for p in paths:
        with tifffile.TiffFile(str(p)) as tf:
            for page in tf.pages:
                yield page.asarray()


def _shrink(a, f):
    if f == 1:
        return a
    h, w = (a.shape[0] // f) * f, (a.shape[1] // f) * f
    return a[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))


def _jpeg(a8) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(a8, "L").save(buf, "JPEG", quality=72)
    return buf.getvalue()


def _shift_sign(paths, ops, yoff, xoff) -> int:
    """+1 or -1: which way to move a frame so it lines up with the average picture.

    Decided from the data instead of trusted from memory: the frames that moved most are
    shifted both ways and compared with the registered average picture."""
    import numpy as np
    if ops.get("meanImg") is None:
        return 0
    mean = np.asarray(ops["meanImg"], float)
    move = (np.abs(yoff) + np.abs(xoff))[:400]      # the first 400 frames are enough to tell
    if move.max() < 1:
        return 0
    pick = set(np.argsort(move)[-8:].tolist())
    score = {1: 0.0, -1: 0.0}
    m = mean - mean.mean()
    for i, fr in enumerate(_frames(paths)):
        if i in pick:
            f = fr.astype(float)        # (brightness scale does not matter here)
            for s in (1, -1):
                g = np.roll(f, (s * int(yoff[i]), s * int(xoff[i])), axis=(0, 1))
                score[s] += float(((g - g.mean()) * m).sum())
        if i >= max(pick):
            break
    return 1 if score[1] >= score[-1] else -1


def build(plane0: Path, progress=None) -> Path:
    import numpy as np
    ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
    paths = sources(plane0)
    n, fps = int(ops["nframes"]), float(ops["fs"])
    ly, lx = int(ops["Ly"]), int(ops["Lx"])
    f = max(1, int(np.ceil(max(ly, lx) / TARGET_PX)))
    group = max(1, int(round(fps / SHOW_FPS)))
    while n / group > MAX_FRAMES:
        group += 1
    n_out = n // group

    # A recording whose start was left out (tools/trim_start.py): its traces begin `skip`
    # frames into the movie files, so the movie has to begin there too.
    skip = int(ops.get("trimmed_start_frames", 0) or 0)
    yall = np.asarray(ops.get("yoff", np.zeros(n + skip)), int)
    xall = np.asarray(ops.get("xoff", np.zeros(n + skip)), int)
    moved = len(yall) >= n + skip and len(xall) >= n + skip and (np.abs(yall).max() + np.abs(xall).max()) >= 1
    sign = _shift_sign(paths, ops, yall, xall) if moved else 0
    yoff, xoff = yall[skip:skip + n], xall[skip:skip + n]

    # Suite2p halves 16-bit camera values when it reads a .tif, so its average picture can
    # be half as bright as the file. Find out which from the first frame.
    mean_full = np.asarray(ops["meanImg"], float)
    first = next(_frames(paths[:1])).astype(float)
    if first.shape != (ly, lx):
        raise MovieProblem("The movie files are a different size than the analyzed recording.")
    scale = 2.0 if first.mean() / max(mean_full.mean(), 1e-9) > 1.5 else 1.0
    mean_small = _shrink(mean_full, f)
    lo = float(np.percentile(mean_small, 1))
    top = ops.get("max_proj")
    hi = float(np.percentile(mean_small, 99.9)) * 1.8
    if top is not None and np.size(top):
        hi = max(hi, float(np.percentile(np.asarray(top, float), 99.9)) + lo)
    hi = max(hi, lo + 1.0)
    floor = float(np.median(mean_small))          # keeps dark background from flickering

    blobs, sizes = [], []
    acc, k, done = None, 0, 0
    for i, fr in enumerate(_frames(paths), -skip):
        if i < 0:
            continue
        if i >= n_out * group:
            break
        if fr.shape != (ly, lx):
            raise MovieProblem("The movie files are a different size than the analyzed recording.")
        a = fr.astype(np.float32) / scale
        if sign:
            a = np.roll(a, (sign * int(yoff[i]), sign * int(xoff[i])), axis=(0, 1))
        acc = a if acc is None else acc + a
        k += 1
        if k == group:
            s = _shrink(acc / group, f)
            raw = np.clip((s - lo) / (hi - lo), 0, 1) ** 0.7
            change = np.clip((s - mean_small) / (mean_small + floor) / CHANGE_WHITE, 0, 1) ** 0.7
            for img in (raw, change):
                b = _jpeg((img * 255).astype(np.uint8))
                blobs.append(b)
                sizes.append(len(b))
            acc, k = None, 0
            done += 1
            if progress and done % 10 == 0:
                progress(done, n_out)
    if done < n_out:
        raise MovieProblem("The movie files hold fewer frames than the analyzed recording.")

    offsets = [0]
    for sz in sizes:
        offsets.append(offsets[-1] + sz)
    head = json.dumps({"version": VERSION, "width": int(mean_small.shape[1]), "height": int(mean_small.shape[0]),
                       "frames": n_out, "seconds_per_frame": group / fps, "shrink": f,
                       "frames_averaged": group, "lined_up": bool(sign), "offsets": offsets}).encode()
    out = movie_file(plane0)
    tmp = out.with_suffix(".part")
    with open(tmp, "wb") as fh:
        fh.write(MAGIC + struct.pack("<I", len(head)) + head)
        for b in blobs:
            fh.write(b)
    tmp.replace(out)
    return out


def prepare(plane0: Path) -> dict:
    """Start making the small copy if it is not there; say how far it is."""
    key = str(plane0)
    if ready(plane0):
        _status.pop(key, None)
        return {"state": "ready", "bytes": movie_file(plane0).stat().st_size}
    with _lock:
        st = _status.get(key)
        if st and st.get("error"):
            _status.pop(key)
            return {"state": "failed", "problem": st["error"]}
        if st:
            return {"state": "making", "done": st["done"], "total": st["total"]}
        st = _status[key] = {"done": 0, "total": 0, "error": None}

    def work():
        try:
            build(plane0, lambda d, t: st.update(done=d, total=t))
            _status.pop(key, None)
        except MovieProblem as exc:
            st["error"] = str(exc)
        except Exception as exc:
            st["error"] = f"The movie could not be read ({type(exc).__name__}: {exc})."
    threading.Thread(target=work, daemon=True).start()
    return {"state": "making", "done": 0, "total": 0}

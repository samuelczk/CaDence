"""The app (app/): its logic and its local server, without real data and without a network.

Run with the `gui` environment's Python:   python tests/test_app.py
Covers: reading the folder check and a run's log into words, the outline of a cell, group
names, the plate map with several labels, how clumped a picture is, leaving out the first
seconds of a movie, the paired tests behind "across plates" and "before and after", reading a
comparison back into graphs for slides, which files the app may show, and that the server
answers only this computer and only the window that holds the key.

Optional, on a machine with a real install: set CNP_APP_TEST_FOLDER to an already analyzed
folder (for example the example movies) and CNP_CONDA_BASE to the install's conda folder;
the test then also reads the cells, traces and firing times of every recording in it and
checks that the firing times agree with the workbook.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REAL_FOLDER = os.environ.get("CNP_APP_TEST_FOLDER")
REAL_BASE = os.environ.get("CNP_CONDA_BASE") if REAL_FOLDER else None
TMP = Path(tempfile.mkdtemp(prefix="cnp_app_test_")).resolve()    # macOS: /var is a link
(TMP / "install" / "conda" / "envs").mkdir(parents=True)             # looks like an install
os.environ["CNP_CONDA_BASE"] = REAL_BASE or str(TMP / "install" / "conda")
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO / "app"))

import numpy as np  # noqa: E402

import engine  # noqa: E402
import movie  # noqa: E402
import plate_report  # noqa: E402

# Whatever install is used, the tests keep their notes (recent folders, waiting list) to themselves.
engine._state_path = lambda: TMP / "app_state.json"
engine._queue_path = lambda: TMP / "app_queue.json"
engine.paired_root = lambda: TMP / "Across plates"
engine.reveal = lambda path: None

CHECK = """\
  B02           1800 frames  180.0s  10.000 Hz (TIF timestamps)         run
  C02_s1         600 frames   60.0s  10.000 Hz (TIF timestamps)         SKIP (done)  [2 parts joined]
  C02_s2         300 frames   30.0s  9.990 Hz (exposure header)         REDO (detection settings changed)
  odd_name       400 frames      ?  NO RATE -> pass --fps              run  cell 16 um = 11.7 px
"""
LOG = CHECK + """
[1/3] B02  (1800 frames)
some suite2p chatter
[2/3] C02_s2  (300 frames)
[3/3] odd_name  (400 frames)

SUMMARY
  B02        ok      25 cells   61s
  C02_s2     ok      12 cells   20s
  odd_name   FAILED  no frame rate   1s

# STAGES 2-3 [1/3] B02
# STAGES 2-3 [2/3] C02_s1
"""


def test_check_and_progress():
    rows = engine.parse_check(CHECK)
    assert [r["id"] for r in rows] == ["B02", "C02_s1", "C02_s2", "odd_name"]
    assert [r["todo"] for r in rows] == ["run", "skip", "redo", "run"]
    assert rows[0]["sec"] == 180.0 and rows[3]["fps"] is None and rows[3]["sec"] is None

    early = LOG[:LOG.index("[2/3]")]
    steps = {r["id"]: r["state"] for r in engine.movie_steps(early, alive=True)}
    assert steps == {"B02": "cells", "C02_s1": "done1", "C02_s2": "waiting", "odd_name": "waiting"}, steps
    frac, words = engine.run_progress(early)
    assert frac == 0.0 and "B02" in words and "1 of 3" in words

    steps = {r["id"]: r for r in engine.movie_steps(LOG, alive=True)}
    assert steps["B02"]["state"] == "done" and steps["C02_s1"]["state"] == "measuring"
    assert steps["C02_s2"]["state"] == "done1"
    assert steps["odd_name"]["state"] == "failed" and "no frame rate" in steps["odd_name"]["note"]
    frac, words = engine.run_progress(LOG)
    assert 0.8 < frac < 1 and "C02_s1" in words

    # The same log once the run is no longer alive: nothing may still claim to be working.
    states = {r["state"] for r in engine.movie_steps(LOG, alive=False)}
    assert not states & {"cells", "measuring"}, states

    # Stage 1 restarted after a freeze: its headings start again at "[1/2]". The bar must
    # not step back, and a movie that froze repeatedly must show as failed.
    frozen = ("[1/3] B02  (600 frames)\n[2/3] B03  (600 frames)\n!! FROZEN: B03 - no processor use\n"
              "[1/2] B03  (600 frames)\n")
    before = engine.run_progress(frozen[:frozen.index("!!")])
    after = engine.run_progress(frozen)
    assert after == before and "B03 (2 of 3)" in after[1], (before, after)
    frac, words = engine.run_progress(frozen + "[2/2] C02  (600 frames)\n")
    assert "C02 (3 of 3)" in words and frac > after[0], (frac, words)
    assert engine.stage1_place([("1", "3", "B02"), ("2", "3", "B03")]) == (2, 3, "B03")   # no restart: unchanged
    gave_up = (frozen + "[1/1] C02  (600 frames)\n\nSUMMARY\n"
               "  C02          ok       25 cells                  7s  \n"
               "  B03          FAILED   froze repeatedly          0s  \n")
    steps = {r["id"]: r for r in engine.movie_steps(gave_up, alive=False)}
    assert steps["B03"]["state"] == "failed" and "froze repeatedly" in steps["B03"]["note"], steps
    assert engine.run_progress(gave_up)[1].endswith("C02 (3 of 3)")


def test_outline():
    # A 2 x 3 block of pixels has an outline of 4 straight sides, 10 pixel-edges long.
    yy, xx = np.mgrid[5:7, 10:13]
    edges = engine.outline_edges(yy.ravel(), xx.ravel())
    segs = [edges[i:i + 4] for i in range(0, len(edges), 4)]
    assert len(edges) % 4 == 0 and len(segs) == 4, segs
    length = sum(abs(x2 - x1) + abs(y2 - y1) for x1, y1, x2, y2 in segs)
    assert length == 10, length
    xs = [v for s in segs for v in (s[0], s[2])]
    ys = [v for s in segs for v in (s[1], s[3])]
    assert (min(xs), max(xs), min(ys), max(ys)) == (10, 13, 5, 7)


def test_groups_and_paths():
    assert engine.tidy_groups({"WT ": ["B02"], "wt": ["B03"], "": ["C02"], "KCNT1": [], "a=b,c": ["D02"]}) \
        == {"WT": ["B02", "B03"], "a b c": ["D02"]}
    assert engine.WELL_RE.match("B02_s3") and not engine.WELL_RE.match("movie_1")

    opened = TMP / "my plate"
    (opened / "RESULTS").mkdir(parents=True)
    inside, outside = opened / "RESULTS" / "graph.png", TMP / "secret.png"
    for p in (inside, outside):
        p.write_bytes(b"\x89PNG\r\n\x1a\n")
    engine.remember_folder(opened)
    assert engine.allowed(inside) and not engine.allowed(outside)
    assert engine.png_file(str(inside)).startswith(b"\x89PNG")
    for bad in (outside, opened / "RESULTS" / "missing.png", Path("/etc/hosts")):
        try:
            engine.png_file(str(bad))
        except engine.Problem:
            continue
        raise AssertionError(f"served a file it should not: {bad}")
    try:                                    # a folder without movies is explained, not opened
        engine.folder_info(str(opened))
    except engine.Problem as exc:
        assert ".tif" in str(exc), exc
    else:
        raise AssertionError("opened a folder without movies")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ask(port, path, *, cookie=None, headers=None, body=None, host=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=None if body is None else json.dumps(body).encode())
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if cookie:
        req.add_header("Cookie", cookie)
    if host:
        req.add_header("Host", host)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_server():
    port, key = free_port(), "test-key-0123456789"
    env = dict(os.environ, CNP_APP_KEY=key, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.Popen([sys.executable, str(REPO / "app" / "server.py"), "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try:
                if ask(port, "/alive")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the server did not start")

        hdr = {"X-CNP": "1", "Content-Type": "application/json"}
        # Without the key: nothing but /alive answers.
        assert ask(port, "/")[0] == 403
        assert ask(port, "/?key=wrong")[0] == 403
        assert ask(port, "/web/app.js")[0] == 403
        assert ask(port, "/call/home", headers=hdr, body={})[0] == 403
        # With the key: a cookie, and the key leaves the address.
        code, headers, _ = ask(port, f"/?key={key}")
        cookie = headers.get("Set-Cookie", "")
        assert code == 302 and headers.get("Location") == "/", (code, dict(headers))
        assert "cnp_key=" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie, cookie
        cookie = cookie.split(";")[0]
        code, headers, page = ask(port, "/", cookie=cookie)
        assert code == 200 and b"/web/app.js" in page
        for name, kind in (("app.js", "text/javascript"), ("app.css", "text/css")):
            code, headers, _ = ask(port, f"/web/{name}", cookie=cookie)
            assert code == 200 and headers["Content-Type"].startswith(kind), name
        assert ask(port, "/web/..%2Fserver.py", cookie=cookie)[0] == 404
        # Calls need the header a plain web form cannot send, and the address of this computer.
        assert ask(port, "/call/home", cookie=cookie, body={})[0] == 403
        assert ask(port, "/call/home", cookie=cookie, headers=hdr, body={}, host="evil.example")[0] == 403
        assert ask(port, "/call/nothing_like_this", cookie=cookie, headers=hdr, body={})[0] == 404
        code, _, raw = ask(port, "/call/home", cookie=cookie, headers=hdr, body={})
        home = json.loads(raw)
        assert code == 200 and home["ok"] and {s["key"] for s in home["result"]["sensors"]} \
            == {"jgcamp8s", "jgcamp8f", "fluo4"}, home
        # A problem the person can fix comes back as words, not as a crash.
        code, _, raw = ask(port, "/call/folder", cookie=cookie, headers=hdr,
                           body={"folder": str(TMP / "no such folder")})
        answer = json.loads(raw)
        assert code == 200 and answer["ok"] is False and answer["problem"], answer
        # Pictures only from folders the person opened.
        assert ask(port, "/picture?file=/etc/hosts", cookie=cookie)[0] == 404
        # A movie that was never prepared is not there; the waiting list answers.
        assert ask(port, "/movie?folder=/tmp&rec=B02", cookie=cookie)[0] == 404
        code, _, raw = ask(port, "/call/queue", cookie=cookie, headers=hdr, body={})
        assert code == 200 and isinstance(json.loads(raw)["result"], list)
        # A body that is not JSON comes back as words too, and the server keeps going.
        req = urllib.request.Request(f"http://127.0.0.1:{port}/call/home", data=b"{not json", method="POST",
                                     headers=dict(hdr, Cookie=cookie))
        with urllib.request.urlopen(req) as r:
            assert json.loads(r.read())["ok"] is False
        assert ask(port, "/alive")[0] == 200
        # The picture the Windows window shows in its title bar.
        code, headers, png = ask(port, "/web/icon.png", cookie=cookie)
        assert code == 200 and headers["Content-Type"].startswith("image/png") and png[:4] == b"\x89PNG"
        # The window program can ask the server to stop (Windows has no polite stop signal);
        # a stranger cannot.
        assert ask(port, "/call/quit", headers=hdr, body={})[0] == 403
        assert ask(port, "/alive")[0] == 200
        code, _, raw = ask(port, "/call/quit", cookie=cookie, headers=hdr, body={})
        assert code == 200 and json.loads(raw)["ok"]
        assert proc.wait(timeout=10) == 0, "the server did not stop when asked"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def fake_recording(shifts, offs_sign):
    """A tiny recording folder: a spot that jitters by `shifts`, with Suite2p-style notes."""
    import tifffile
    plate = Path(tempfile.mkdtemp(prefix="plate_", dir=TMP))
    plane0 = plate / "B02" / "suite2p" / "plane0"
    plane0.mkdir(parents=True)
    yy, xx = np.mgrid[0:48, 0:48]
    base = 100 + 900 * np.exp(-((yy - 20) ** 2 + (xx - 28) ** 2) / 18.0)
    n = len(shifts)
    frames = np.stack([np.roll(base * (1.6 if i == n // 2 else 1.0), s, axis=(0, 1)) for i, s in enumerate(shifts)])
    tif = plate / "Movie_B02_s1.tif"
    tifffile.imwrite(tif, frames.astype(np.uint16))
    np.save(plane0 / "ops.npy", {"nframes": n, "fs": 10.0, "Ly": 48, "Lx": 48, "meanImg": base / 2.0,
                                 "yoff": np.array([offs_sign * s[0] for s in shifts]),
                                 "xoff": np.array([offs_sign * s[1] for s in shifts])})
    (plane0 / "frame_trim.json").write_text(json.dumps({"n_trimmed": 2, "raw_tifs": [str(tif)]}))
    return plate, plane0, base


def test_movie():
    from PIL import Image
    import io
    shifts = [(0, 0), (3, -2), (-2, 4), (0, 0), (5, 1), (-4, -3), (1, 1), (0, 0)] * 3
    for sign in (1, -1):          # whichever way Suite2p wrote its offsets, the frames must end up lined up
        plate, plane0, base = fake_recording(shifts, sign)
        assert not movie.ready(plane0)
        out = movie.build(plane0)
        head = movie.read_header(out)
        assert movie.ready(plane0) and head["frames"] == len(shifts) and len(head["offsets"]) == 2 * len(shifts) + 1
        assert head["lined_up"] and (head["width"], head["height"]) == (48, 48), head
        raw = out.read_bytes()

        def frame(k, which):
            a, b = head["offsets"][2 * k + which], head["offsets"][2 * k + which + 1]
            return np.asarray(Image.open(io.BytesIO(raw[head["data_start"] + a:head["data_start"] + b])), float)
        peaks = {np.unravel_index(frame(k, 0).argmax(), (48, 48)) for k in range(len(shifts))}
        assert all(abs(y - 20) <= 1 and abs(x - 28) <= 1 for y, x in peaks), (sign, peaks)
        mid = len(shifts) // 2          # the one bright frame stands out in "changes only"
        assert frame(mid, 1).max() > 100 and frame(mid - 1, 1).max() < 40, (frame(mid, 1).max(), frame(mid - 1, 1).max())
        # If the plate folder was moved, the movie file is found again next to the recording.
        moved = plate.with_name(plate.name + "_moved")
        plate.rename(moved)
        assert movie.sources(moved / "B02" / "suite2p" / "plane0")[0].parent == moved
    gone = moved / "Movie_B02_s1.tif"
    gone.unlink()
    try:
        movie.sources(moved / "B02" / "suite2p" / "plane0")
        raise AssertionError("a missing movie file must be reported")
    except movie.MovieProblem as exc:
        assert "not reachable" in str(exc)


def test_cautions_pictures_report_queue():
    plate, plane0, _ = fake_recording([(0, 0)] * 5, 1)
    w = engine.list_warnings(plane0, {"Cells tracked": "40", "Cells that fired (active)": "3",
                                      "Recording length (min)": "0.5"})
    assert len(w) == 3 and "Only 3 cells fired" in w[0] and "short (30 seconds)" in w[1] and "last 2 frames" in w[2], w
    assert not any("short" in x for x in engine.list_warnings(plane0, {"Recording length (min)": "0.5"}, pretend=True))
    assert "No cells" in engine.list_warnings(plane0, {"Cells tracked": "0", "Cells that fired (active)": "0"})[0]
    assert engine.list_warnings(Path(TMP / "nowhere"), {"Cells tracked": "40", "Cells that fired (active)": "30",
                                                        "Recording length (min)": "3.0"}) == []
    # Far more firings in the first 30 s than later is pointed out; an even movie is not.
    even = list(np.linspace(0, 179, 360))
    assert engine.start_excess(even, 180.0) is None
    assert "first 30 seconds" in engine.start_excess(list(np.linspace(0, 29, 200)) + even, 180.0)
    assert engine.start_excess(list(np.linspace(0, 29, 200)), 60.0) is None          # too short to say

    engine.remember_folder(plate)
    png = "data:image/png;base64," + __import__("base64").b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()
    a = engine.save_picture(str(plate), "B02 cells: ../x", png)
    b = engine.save_picture(str(plate), "B02 cells: ../x", png)
    assert Path(a["path"]).parent == plate / "RESULTS" / "pictures" and a["name"] != b["name"], (a, b)
    assert "/" not in a["name"] and ".." not in a["name"], a
    for bad in ("data:text/html;base64,AAAA", "data:image/png;base64," + "QUJD"):
        try:
            engine.save_picture(str(plate), "x", bad)
            raise AssertionError("only real PNG pictures may be saved")
        except engine.Problem:
            pass

    recs = [{"id": "B02", "well": "B02", "analyzed": True, "warnings": ["Only 3 cells fired. <b>"],
             "tiles": [{"label": lab, "value": v} for lab, v in
                       (("Cells", "40"), ("Fired", "7.5%"), ("Rate", "1.20"), ("Togetherness", "0.78"), ("Bursts", "4"))]},
            {"id": "C02", "well": "C02", "analyzed": False, "tiles": [], "note": "not yet"}]
    page = plate_report.build(Path("/x/My <plate>"), recs, {"groups": {}, "result": None}, {"sensor": "jgcamp8s"}, "0.0")
    assert "My &lt;plate&gt;" in page and "&lt;b&gt;" in page and "<b>B02</b>" in page and "0.78" in page
    assert "not analyzed yet" in page and "<script" not in page

    started = []
    engine._runner_alive = lambda pid: True          # pretend the runner is there: nothing is started
    q = engine.queue_add(str(plate), "jgcamp8s", "Lippmann iNeurons, 10X")
    assert [i["name"] for i in q] == [plate.name]
    assert len(engine.queue_add(str(plate), "fluo4", "Lippmann iNeurons, 10X")) == 1       # no doubles
    item = engine.queue_next()
    assert item["folder"] == str(plate) and item["sensor"] == "fluo4" and engine.queue_next() is None
    engine.queue_add(str(plate), "fluo4", "Lippmann iNeurons, 10X")
    assert engine.queue_remove(str(plate)) == []
    try:
        engine.queue_add(str(plate), "not a sensor", "x")
        raise AssertionError("a waiting-list entry needs a sensor")
    except engine.Problem:
        pass


def test_plate_map():
    """The plate map with several labels: tidying, what gets compared, where its files go,
    and that a map saved by the older app (one set of groups) still opens."""
    layers = engine.tidy_layers([
        {"name": " Genotype ", "groups": {"WT": ["B02", "B03", "B02"], "wt ": ["B04"], "KCNT1": ["C02", "B03"], "": ["D02"]}},
        {"name": "genotype", "groups": {"x": ["B02"]}},
        {"name": "", "groups": {}}, "junk"])
    assert [x["name"] for x in layers] == ["Genotype", "genotype (2)", "Label 3", "Label 4"]
    assert layers[0]["groups"] == {"WT": ["B02", "B03", "B04"], "KCNT1": ["C02"]}, layers[0]     # a well is in one group only
    assert len(engine.tidy_layers([{"name": f"L{i}"} for i in range(20)])) == engine.MAP_LAYERS_MAX
    two = engine.tidy_layers([{"name": "Genotype", "groups": {"WT": ["B02"], "KCNT1": ["C02"]}},
                              {"name": "Coating", "groups": {"PDL": ["B02", "C02"]}}])
    assert engine.tidy_only({"layer": "Coating", "value": "PDL"}, two, "Genotype") == {"layer": "Coating", "value": "PDL"}
    for bad in ({"layer": "Coating", "value": "nope"}, {"layer": "Genotype", "value": "WT"}, {"layer": "x"}, "PDL", None):
        assert engine.tidy_only(bad, two, "Genotype") is None, bad
    assert engine.compare_key("Genotype", None) == "Genotype"
    assert engine.compare_key("Genotype", {"layer": "Coating", "value": "PDL"}) == "Genotype | Coating = PDL"
    plate = TMP / "map plate"
    usual = engine.comparison_files(plate, "wells")
    other = engine.comparison_files(plate, "wells", "Genotype | Coating = PDL/../x")
    assert usual == plate / "RESULTS" / "map plate_plate_comparison.xlsx"
    assert other.parent.parent == plate / "RESULTS" / "comparisons" and other.name == usual.name, other
    assert engine.comparison_files(plate, "names").name == "group_comparison.xlsx"
    assert engine.tidy_plate({"filmed": " 2026-01-02 ", "notes": "a\n b", "evil": "x"}) \
        == {"filmed": "2026-01-02", "batch": "", "age": "", "notes": "a b"}

    (plate / "RESULTS").mkdir(parents=True)
    saved = plate / "RESULTS" / engine.GROUPS_FILE
    old_result = {"workbook": "w.xlsx", "names": ["WT", "KCNT1"], "counts": [1, 1], "made": "x"}
    saved.write_text(json.dumps({"kind": "wells", "groups": {"WT": ["B02"], "KCNT1": ["C02"]}, "result": old_result}))
    m = engine.load_map(plate, "wells")                    # as the app wrote it before 2026-12-28
    assert m["layers"] == [{"name": "Group", "groups": {"WT": ["B02"], "KCNT1": ["C02"]}}] and m["results"] == {"Group": old_result}
    assert engine.load_map(plate, "names")["layers"] == []                 # saved for another kind of folder
    m["layers"] = two
    m["results"] = {"Genotype": dict(old_result, by="Genotype"), "Gone | a = b": dict(old_result, by="Gone")}
    m["plate"] = engine.tidy_plate({"batch": "diff 3"})
    assert m["excluded"] == {} and engine.tidy_excluded(["B02"]) == {}
    m["excluded"] = engine.tidy_excluded({" C02 ": " out  of\n focus ", "": "x", "D09": None})
    assert m["excluded"] == {"C02": "out of focus", "D09": ""}
    assert engine.excluded_words(m["excluded"]) == "C02 (out of focus); D09 (no reason given)"
    engine.write_map(plate, "wells", m)
    back = json.loads(saved.read_text())
    assert back["groups"] == two[0]["groups"] and back["result"]["by"] == "Genotype"       # still readable by an older app
    again = engine.load_map(plate, "wells")
    assert again["layers"] == two and list(again["results"]) == ["Genotype"] and again["plate"]["batch"] == "diff 3"
    assert again["excluded"] == {"C02": "out of focus", "D09": ""}          # the well stays in its group, marked
    notes = dict(engine.map_notes(again, "Genotype", {"layer": "Coating", "value": "PDL"}))
    assert notes["Compared by"] == "Genotype" and "Coating is PDL" in notes["Only the wells where"]
    assert notes["Plate map: Coating"] == "PDL: B02, C02" and notes["Plate: batch or differentiation"] == "diff 3"
    assert all("=" not in k for k in notes), notes                         # they travel as KEY=TEXT

    recs = [{"id": w, "well": w, "analyzed": True, "warnings": [],
             "tiles": [{"label": x, "value": "1"} for x in "abcde"]} for w in ("B02", "C02")]
    info = {"kind": "wells", "wells": ["B02", "C02"], "rows": ["B", "C"], "cols": ["02"], "layers": two,
            "colours": engine.GROUP_COLOURS, "plate": again["plate"], "plate_fields": engine.PLATE_FIELDS, "result": None,
            "excluded": {"C02": "out of <focus>"}}
    clump = {"recordings": {"B02": {"used": True, "clumped": 41.6}, "C02": {"used": False, "clumped": None}}}
    page = plate_report.build(plate, recs, info, {}, "0.0", clump)
    assert "What is in each well" in page and "Coating" in page and "diff 3" in page and "not been compared yet" in page
    assert "Cells in clumps" in page and "42%" in page and "<script" not in page
    assert "Left out of every comparison on purpose" in page and "C02 (out of &lt;focus&gt;)" in page


def test_clumping():
    """How clumped a picture is: scattered single cells are not a clump, a packed patch is;
    and the check of one picture before filming."""
    import clumping
    import tifffile
    from PIL import Image
    um, rng = 1.3656, np.random.default_rng(3)
    yy, xx = np.mgrid[0:512, 0:512]
    blob = lambda y, x: 900 * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2 * 3.5 ** 2))
    alone = sum(blob(y, x) for y in range(40, 512, 110) for x in range(40, 512, 110))       # 25 cells, 150 um apart
    patch = sum(blob(y, x) for y in range(300, 400, 11) for x in range(300, 400, 11))       # ~80 cells in 135 x 135 um
    noisy = lambda img: rng.poisson(200 + img).astype(np.float64)
    _, mask, raw = clumping.measure_picture(noisy(alone), um)
    vals = clumping.pooled([raw])
    assert raw["n_clumps"] == 0 and not mask.any() and vals[clumping.MEASURES[0]] == 0, raw
    assert 1 < vals[clumping.MEASURES[2]] < 15, vals                        # the cells themselves were seen
    _, mask, raw = clumping.measure_picture(noisy(alone + patch), um)
    vals = clumping.pooled([raw])
    assert raw["n_clumps"] == 1 and mask[350, 350] and not mask[40, 40], raw
    assert 50 < vals[clumping.MEASURES[0]] < 98, vals                       # most, not all, of the cells are in it
    assert clumping.mask_image(mask).shape == (512, 512, 4) and clumping.clean(float("nan")) is None

    engine.remember_folder(TMP)
    tif, png, movie_tif = TMP / "still.tif", TMP / "still.png", TMP / "short movie.tif"
    tifffile.imwrite(tif, noisy(alone + patch).astype(np.uint16))
    tifffile.imwrite(movie_tif, np.stack([noisy(alone + patch) for _ in range(6)]).astype(np.uint16))
    Image.fromarray(np.clip(noisy(alone + patch) / 5, 0, 255).astype(np.uint8)).save(png)
    need = engine.clump_check(str(tif))
    assert need["need_pixel_size"] and need["name"] == "still.tif"         # never guessed
    for path, frames in ((tif, 1), (movie_tif, 6), (png, 1)):
        r = engine.clump_check(str(path), um)
        assert r["frames_used"] == frames and r["clumps"] == 1 and 50 < r["clumped"] < 98, (path.name, r["clumped"])
        assert r["picture"].startswith("data:image/png;base64,") and r["mask"].startswith("data:image/png;base64,")
        assert r["um_per_px"] == um and r["field_um"] == [699, 699] and r["context"] == []
    for bad, um_ in ((TMP / "nothing.tif", um), (TMP / "app_state.json", um), (tif, "0"), (tif, "abc")):
        try:
            out = engine.clump_check(str(bad), um_)
            assert out.get("need_pixel_size"), "a bad pixel size must be asked for again"
        except engine.Problem:
            pass
    (TMP / "tiny.png").write_bytes(b"\x89PNG\r\n\x1a\nnot a picture")
    try:
        engine.clump_check(str(TMP / "tiny.png"), um)
        raise AssertionError("a broken picture must be explained, not crash")
    except engine.Problem:
        pass
    assert engine.set_clump_limit("60") == {"limit": 60.0} and engine.clump_check(str(tif), um)["limit"] == 60.0
    assert engine.set_clump_limit("150") == {"limit": None} and engine.set_clump_limit("") == {"limit": None}
    # No recordings: nothing to measure, and nothing is started.
    assert engine.clumping(str(TMP / "map plate"))["recordings"] == {}


def test_start_left_out():
    """Leaving out the first seconds of every movie: a copy is cut, the recording is only read."""
    import trim_start
    plate = TMP / "fade plate"
    src = plate / "B02" / "suite2p" / "plane0"
    src.mkdir(parents=True)
    rng, n = np.random.default_rng(5), 900
    F = rng.normal(100, 5, (4, n)).astype(np.float32)
    np.save(src / "F.npy", F)
    np.save(src / "Fneu.npy", F * 0.5)
    np.save(src / "spks.npy", F * 0)
    np.save(src / "iscell.npy", np.ones((4, 2)))
    np.save(src / "stat.npy", np.array([{"ypix": np.arange(3)}] * 4, dtype=object), allow_pickle=True)
    np.save(src / "ops.npy", {"fs": 10.0, "nframes": n, "Ly": 8, "Lx": 8,
                              "yoff": np.zeros(n, int), "xoff": np.zeros(n, int)})
    (src / "cell_rule.json").write_text("{}")
    before = {p.name: p.read_bytes() for p in src.iterdir()}
    out = trim_start.folder_for(plate, 20)
    assert out.parent == plate and out.name == "fade plate (first 20 s left out)"
    made, words = trim_start.make(src, out / "B02", 20)
    dst = out / "B02" / "suite2p" / "plane0"
    assert made and "200 of 900" in words, words
    assert np.array_equal(np.load(dst / "F.npy"), F[:, 200:]) and np.load(dst / "Fneu.npy").shape == (4, 700)
    ops = np.load(dst / "ops.npy", allow_pickle=True).item()
    assert ops["nframes"] == 700 and ops["trimmed_start_frames"] == 200 and len(ops["yoff"]) == n
    assert (dst / "cell_rule.json").is_file() and (dst / "stat.npy").is_file()
    assert trim_start.trimmed_seconds(out) == 20 and trim_start.trimmed_seconds(plate) is None
    assert {p.name: p.read_bytes() for p in src.iterdir()} == before, "the recording itself must only be read"
    assert trim_start.make(src, out / "B02", 20)[0] is False            # nothing changed: the copy is kept
    (dst / "B02_metrics.xlsx").write_bytes(b"a result of the old copy")
    st = (src / "iscell.npy").stat()
    os.utime(src / "iscell.npy", ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))    # the cell list was chosen again
    assert trim_start.make(src, out / "B02", 20)[0] is True and not (dst / "B02_metrics.xlsx").exists()
    foreign = plate / "someone elses folder"
    (foreign / "suite2p" / "plane0").mkdir(parents=True)
    for args, word in (((src, out / "B02", 80), "at least"), ((dst, plate / "twice", 5), "already"),
                       ((src, foreign, 20), "not made by this program")):
        try:
            trim_start.make(*args)
            raise AssertionError(f"must be refused: {word}")
        except trim_start.TrimProblem as exc:
            assert word in str(exc), exc
    assert (foreign / "suite2p" / "plane0").is_dir() and not (plate / "twice").exists()
    for bad in (0, -5, "abc", 5000, None):
        try:
            trim_start.check_seconds(bad)
            raise AssertionError(f"{bad!r} seconds must be refused")
        except trim_start.TrimProblem:
            pass
    assert engine.skip_seconds("") is None and engine.skip_seconds(0) is None and engine.skip_seconds("20") == 20.0
    try:
        engine.skip_seconds("-3")
        raise AssertionError("a negative number of seconds must be refused")
    except engine.Problem:
        pass
    argv = engine.analyze_argv(plate, "jgcamp8s", "x", skip_start=20)
    assert argv[-2:] == ["--skip-start", "20"]
    assert "--skip-start" not in engine.analyze_argv(plate, "jgcamp8s", "x", dry_run=True, skip_start=20)
    # The copies open as a folder of their own, and begin with the plate map of the whole movies.
    (plate / "RESULTS").mkdir()
    (plate / "RESULTS" / engine.GROUPS_FILE).write_text(json.dumps(
        {"kind": "wells", "layers": [{"name": "Genotype", "groups": {"WT": ["B02"]}}], "plate": {"batch": "b1"},
         "results": {"Genotype": {"workbook": "gone.xlsx"}}}))
    info = engine.folder_info(str(out))
    assert info["trimmed"] == 20 and info["whole"] == str(plate) and info["movies"] == 0
    m = engine.load_map(out, "wells")
    assert m["layers"] == [{"name": "Genotype", "groups": {"WT": ["B02"]}}] and m["plate"]["batch"] == "b1" and m["results"] == {}
    try:
        engine.start(str(out), "jgcamp8s", "x", skip_start=10)
        raise AssertionError("leaving out the start twice must be refused")
    except engine.Problem as exc:
        assert "already" in str(exc)

    # The small movie of such a copy begins where its traces begin.
    from PIL import Image
    import io
    shifts = [(0, 0), (3, -2), (-2, 4), (0, 0), (5, 1), (-4, -3), (1, 1), (0, 0)] * 3
    _plate, plane0, _base = fake_recording(shifts, 1)
    ops = np.load(plane0 / "ops.npy", allow_pickle=True).item()
    ops.update(nframes=len(shifts) - 5, trimmed_start_frames=5)
    np.save(plane0 / "ops.npy", ops)
    made = movie.build(plane0)
    head, raw = movie.read_header(made), made.read_bytes()

    def frame(k, which):
        a, b = head["offsets"][2 * k + which], head["offsets"][2 * k + which + 1]
        return np.asarray(Image.open(io.BytesIO(raw[head["data_start"] + a:head["data_start"] + b])), float)
    bright = len(shifts) // 2 - 5            # the one bright frame, counted from the new start
    assert head["frames"] == len(shifts) - 5 and head["lined_up"]
    assert frame(bright, 1).max() > 100 and frame(bright - 1, 1).max() < 40 and frame(bright + 1, 1).max() < 40
    peaks = {np.unravel_index(frame(k, 0).argmax(), (48, 48)) for k in range(head["frames"])}
    assert all(abs(y - 20) <= 1 and abs(x - 28) <= 1 for y, x in peaks), peaks


def test_suggest_seconds():
    """Where a burst of firing at the start of a movie ends, from the firing times alone."""
    rng = np.random.default_rng(3)
    usual = rng.uniform(0, 180, 360)                                # 2 firings a second, all movie long
    assert engine.fade_end(usual, 180) is None, "a movie that fires evenly has nothing to leave out"
    assert engine.fade_end(np.r_[usual, rng.uniform(0, 12, 300)], 180) in (11.0, 12.0)
    assert engine.fade_end(np.r_[usual, rng.uniform(0, 25, 600)], 180) in (23.0, 24.0, 25.0)
    assert engine.fade_end(np.r_[usual, rng.uniform(0, 12, 300)], 60) is None, "too short to judge"
    assert engine.fade_end([], 180) is None and engine.fade_end(rng.uniform(0, 5, 10), 180) is None
    quiet_then_busy = rng.uniform(60, 180, 500)                     # more firing later is not a start burst
    assert engine.fade_end(quiet_then_busy, 180) is None
    # A folder of six 3-minute movies: four start with a burst that is over by 12 s, one by
    # 40 s (the odd one out), one has none.
    ends = [12, 12, 12, 12, 40, None]
    movies = {f"B0{i}": {"event_times": usual if e is None else np.r_[usual, rng.uniform(0, e, 40 * e)],
                         "dff": np.zeros((3, 1800)), "fps": 10.0} for i, e in enumerate(ends, 2)}
    real = engine.plate_books, engine.viewer_data
    try:
        engine.plate_books = lambda folder: {rid: TMP / rid / "x.xlsx" for rid in movies}
        engine.viewer_data = lambda plane0: movies[Path(plane0).name]
        sug = engine.suggest_skip(str(TMP))
        assert sug["judged"] == 6 and sug["with_burst"] == 5 and sug["seconds"] == 40, sug   # few movies: cover them all
        assert "5 of 6 movies" in sug["words"] and "40 seconds" in sug["words"]
        for m_ in list(movies)[4:]:
            del movies[m_]
        sug = engine.suggest_skip(str(TMP))
        assert sug["seconds"] == 15 and "4 of 4" in sug["words"], sug       # 12 s, a margin, rounded up to 5
        movies.clear()
        movies["B02"] = {"event_times": usual, "dff": np.zeros((3, 1800)), "fps": 10.0}
        sug = engine.suggest_skip(str(TMP))
        assert sug["seconds"] is None and "nothing to leave out" in sug["words"]
    finally:
        engine.plate_books, engine.viewer_data = real
    try:
        engine.suggest_skip(str(TMP / "fade plate" / "fade plate (first 20 s left out)"))
        raise AssertionError("a folder with its start already left out has nothing to suggest")
    except engine.Problem:
        pass


def test_paired_and_slides():
    """Comparisons where every sample has a partner (plates; before and after), and reading a
    plate comparison workbook back into graphs for slides."""
    import openpyxl
    from scipy import stats
    import figures
    import paired_compare as pc
    st = pc.paired([1, 2, 3], [2, 4, 7])
    assert st["n"] == 3 and st["up"] == 3 and st["down"] == 0 and abs(st["diff"] - 7 / 3) < 1e-5, st
    assert abs(st["p"] - stats.ttest_rel([2, 4, 7], [1, 2, 3]).pvalue) < 1e-7 and 0.11 < st["p"] < 0.13
    assert abs(pc.paired([2, 4, 7], [1, 2, 3])["diff"] + 7 / 3) < 1e-5            # difference = second - first
    two = pc.paired([1, 2], [3, 1])
    assert two["p"] is None and "at least 3" in two["why"] and (two["up"], two["down"]) == (1, 1)
    same = pc.paired([1, 2, 3], [2, 3, 4])
    assert same["p"] is None and "same" in same["why"] and same["up"] == 3
    noise = pc.paired([0.1 + 0.2, 0.3, 0.3], [0.3, 0.3, 0.1 + 0.2])
    assert noise["p"] is None, "rounding noise must not be tested as if it were a difference"
    assert pc.paired([], [])["n"] == 0 and pc.clean(float("nan")) is None

    book = TMP / "a comparison.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Key Numbers"
    f = "=AVERAGE(B4:D4)"
    for row in (["Group", "WT  (n = 3 wells)", None, None, None, None, "KCNT1  (n = 3 wells)", None, None, None, None, None],
                ["Measure", "B02", "B03", "B04", "WT mean", "WT sd", "C02", "C03", "C04", "KCNT1 mean", "KCNT1 sd", "What it means"],
                ["HOW MANY"],
                ["Percent active", 0.5, 0.6, 0.7, f, f, 0.2, 0.3, 0.25, f, f, "words"],
                ["Togetherness", 0.4, 0.5, 0.45, f, f, 0.1, "n/a", 0.05, f, f, "words"],
                ["...as a p-value", 0.01, 0.02, 0.03, f, f, 0.5, 0.6, 0.7, f, f, "words"],
                ["Cell teams", "underpowered", "underpowered", "underpowered", "", "", "underpowered", "underpowered", "underpowered"],
                [None],
                ["A note under the table", 1, 2, 3]):
        ws.append(row)
    for c in range(2, 10):
        ws.cell(4, c).number_format = "0%"
    wb.save(book)
    t = figures.read_key_numbers(book)
    assert t["groups"] == {"WT": ["B02", "B03", "B04"], "KCNT1": ["C02", "C03", "C04"]}, t["groups"]
    assert [r["measure"] for r in t["rows"]] == ["Percent active", "Togetherness", "...as a p-value"]
    assert t["rows"][0]["pct"] and t["rows"][0]["values"]["B02"] == 50.0 and t["rows"][1]["values"]["C03"] is None
    figs = figures.from_workbook(book)
    assert [g["title"] for g in figs] == ["Percent active", "Togetherness"]           # a p-value is not drawn
    assert abs(figs[0]["p"] - stats.ttest_ind([50, 60, 70], [20, 30, 25], equal_var=False).pvalue) < 1e-9
    assert figs[1]["p"] is None and "fewer than 3" in figs[1]["why"] and figs[1]["groups"][1]["values"] == [0.1, 0.05]
    assert figures.width_of(figs[0]) == 1.0 and figures.safe("How / often?") == "How_often"
    engine.remember_folder(TMP)
    listed = engine.slide_list(str(book))
    assert [g["title"] for g in listed["graphs"]] == ["Percent active", "Togetherness"] and listed["graphs"][0]["headline"]
    for bad in (str(TMP / "nothing.xlsx"), str(TMP / "app_state.json"), str(Path(tempfile.gettempdir()) / "elsewhere.xlsx")):
        try:
            engine.slide_list(bad)
            raise AssertionError(f"{bad} must not be read")
        except engine.Problem:
            pass
    for call in (lambda: engine.across([], "Genotype"), lambda: engine.across([str(TMP)], "Genotype"),
                 lambda: engine.change(str(TMP), str(TMP)), lambda: engine.slides(str(book), [])):
        try:
            call()
            raise AssertionError("must be refused with words a person can act on")
        except engine.Problem:
            pass
    assert engine.file_name('a/b: "c" | d') == "a b c d" and engine.paired_info()["folders"] == []
    for bad in ([], [{"folder": str(TMP)}], [{"folder": str(TMP)}, {"folder": str(TMP)}],
                [{"folder": str(TMP / f"p{i}")} for i in range(engine.SERIES_MAX + 1)]):
        try:
            engine.series(bad)
            raise AssertionError("must be refused with words a person can act on")
        except engine.Problem:
            pass

    # An install made before 0.2 has no PowerPoint writer: it is added once, and if that
    # cannot be done the pictures are still handed over, with words about the file.
    real_run, calls = engine.run_tool, []

    class Done:
        def __init__(self, code, out=""):
            self.returncode, self.stdout, self.stderr = code, out, ""

    def fake(pip_works):
        def run(argv, **kw):
            argv = [str(a) for a in argv]
            calls.append(argv)
            if "pip" in argv:
                return Done(0 if pip_works else 1)
            have = pip_works and any("pip" in c for c in calls)
            return Done(0, "SLIDES_JSON " + json.dumps(
                {"files": [], "folder": "x", "graphs": 1, **({"pptx": "x/a.pptx"} if have else {"pptx_missing": True})}))
        return run
    try:
        engine.run_tool = fake(False)
        res = engine.slides(str(book), [1], 1, False, "", True, True)
        assert "PowerPoint" in res["pptx_problem"] and "internet" in res["pptx_problem"] and "pptx" not in res
        assert "--pptx" in calls[0] and "--paper" in calls[0] and f"python-pptx=={figures.PPTX_PIN}" in calls[1]
        calls.clear()
        engine.run_tool = fake(True)
        res = engine.slides(str(book), [1], 1, False, "", True)
        assert res["pptx"] == "x/a.pptx" and "pptx_problem" not in res and len(calls) == 3 and "--paper" not in calls[0]
        calls.clear()
        engine.slides(str(book), [1])
        assert "--pptx" not in calls[0] and len(calls) == 1
    finally:
        engine.run_tool = real_run


def real_extras(copy: Path) -> None:
    """With a real install: the start left out, whole folders compared, slide pictures."""
    import shutil
    import openpyxl
    from PIL import Image
    import figures
    info = engine.folder_info(REAL_FOLDER)          # the sensor and settings the folder was analyzed with
    recs = sorted(p.parent.parent.parent.name for p in copy.glob("*/suite2p/plane0/F.npy"))[:2]
    small = copy.parent / "small plate"
    for rid in recs:
        shutil.copytree(copy / rid, small / rid)
    engine.folder_info(str(small))
    engine.start(str(small), info["sensor"], info["profile"], skip_start=10)
    for _ in range(900):
        st = engine.run_status(str(small))
        if st["state"] != "running":
            break
        time.sleep(1)
    assert st["state"] == "ended" and st["outcome"] == "all" and st["ok"] == len(recs), st.get("details")
    cut = Path(st["results_folder"])
    assert cut.parent == small and engine.folder_info(str(cut))["trimmed"] == 10
    for rid in recs:
        whole, less = engine.firings(str(small), rid), engine.firings(str(cut), rid)
        assert less["exact"], f"{rid}: firing times of the shortened movie do not agree with its workbook"
        assert abs(whole["seconds"] - less["seconds"] - 10) < 0.2, (whole["seconds"], less["seconds"])
        late = sum(1 for c in whole["cells"] for t in c["times"] if t >= 10)
        now = sum(len(c["times"]) for c in less["cells"])
        assert abs(now - late) <= max(10, 0.1 * late), f"{rid}: {now} firings without the start, {late} expected"
    assert (small / recs[0] / "suite2p" / "plane0" / f"{recs[0]}_metrics.xlsx").is_file(), "the whole movie's result must stay"

    twin = copy.parent / (copy.name + " twin")
    shutil.copytree(copy, twin)
    engine.folder_info(str(twin))
    table = figures.read_key_numbers(engine.comparison_files(copy, "wells"))
    names = list(table["groups"])
    res = engine.across([str(copy), str(twin)], "genotype")
    assert res["plates"] == [copy.name, twin.name] and res["groups"] == names and Path(res["workbook"]).is_file()
    assert Path(res["folder"]).parent == engine.paired_root(), "the tests must not write into the install"
    for g in res["headline"]:
        row = next(r for r in table["rows"] if r["measure"] == g["measure"])
        for name in names:
            vals = [row["values"][w] for w in table["groups"][name] if row["values"][w] is not None]
            got = g["means"][copy.name][name]
            assert (got is None and not vals) or abs(got - np.mean(vals)) <= 1e-4 * max(1, abs(got)), (g["measure"], name)
        t0 = g["pairs"][0]
        assert t0["p"] is None and t0["n"] in (0, 2) and engine.png_file(g["file"]).startswith(b"\x89PNG")
    for bad in ([str(copy)], [str(copy), str(twin), "nope"]):
        try:
            engine.across(bad, "Genotype" if len(bad) == 1 else "No such label")
            raise AssertionError("must be refused")
        except engine.Problem:
            pass
    ch = engine.change(str(small), str(cut))
    assert ch["wells"] == recs and ch["groups"] == ["All wells"] and any("same part of their movies" in w for w in ch["warnings"])
    assert Path(ch["folder"]).parent == cut / "RESULTS" / "before and after"
    assert all(s["n"] <= len(recs) and s["p"] is None for g in ch["headline"] for s in g["groups"])
    assert len(engine.paired_info()["plates"]) == 1 and len(engine.paired_info()["change"]) == 1
    assert [q["label"] for q in ch["points"]] == ["Before", "After"]
    assert "Per time point" not in openpyxl.load_workbook(ch["workbook"]).sheetnames

    # A series: the same wells at three time points. The test is the first against the last.
    later = copy.parent / "small plate later"
    shutil.copytree(small, later, ignore=shutil.ignore_patterns("* left out)", "RESULTS"))
    engine.folder_info(str(later))
    ser = engine.series([{"folder": str(small), "label": "Day 1"}, {"folder": str(cut)},
                         {"folder": str(later), "label": " Day 9 "}])
    assert [q["label"] for q in ser["points"]] == ["Day 1", "Time 2", "Day 9"] and ser["wells"] == recs
    assert Path(ser["folder"]).parent == later / "RESULTS" / "before and after"
    wb = openpyxl.load_workbook(ser["workbook"])
    assert "Per time point" in wb.sheetnames and [c.value for c in wb["Per well"][1]][3:] == ["Day 1", "Time 2", "Day 9", "Change"]
    for g in ser["headline"]:
        for s_ in g["groups"]:
            assert len(s_["means"]) == 3 and s_["means"][0] == s_["mean_a"] and s_["means"][2] == s_["mean_b"]
            assert s_["diff"] is None or abs(s_["diff"]) < 1e-9, "the same movie at the first and the last time point"
    assert len(engine.paired_info()["change"]) == 2
    try:
        engine.series([{"folder": str(small), "label": "a"}, {"folder": str(later), "label": "A"},
                       {"folder": str(small)}])
        raise AssertionError("a folder may be one time point only")
    except engine.Problem:
        pass

    sug = engine.suggest_skip(str(small))
    assert sug["words"] and (sug["seconds"] is None or 5 <= sug["seconds"] <= 60) and sug["judged"] <= len(recs)

    book = engine.comparison_files(copy, "wells")
    listed = engine.slide_list(str(book))
    assert len(listed["graphs"]) == len(list((book.parent / f"{copy.name}_graphs").glob("[0-9]*.png"))), "the slide list must hold exactly the graphs of the comparison"
    one = engine.slides(str(book), [g["n"] for g in listed["graphs"] if g["headline"]][:2], 1, False, "")
    three = engine.slides(res["figures"], [1, 2, 3], 3, True, "A heading")
    assert len(one["files"]) == 2 and len(three["files"]) == 1
    for f, clear in ((one["files"][0], False), (three["files"][0], True)):
        im = Image.open(f).convert("RGBA")
        assert im.size == (1920, 1080) and (im.getpixel((2, 2))[3] == 0) == clear, (f, im.size)
    assert "pptx" not in one and "paper" not in one
    import zipfile
    deck = engine.slides(ser["figures"], [1, 2, 3], 2, False, "Three <time> points & more", True, True)
    assert not deck.get("pptx_problem"), deck.get("pptx_problem")
    with zipfile.ZipFile(deck["pptx"]) as z:
        names = z.namelist()
        slide = z.read("ppt/slides/slide1.xml").decode("utf-8")
        note = z.read("ppt/notesSlides/notesSlide1.xml").decode("utf-8")
    assert sum(n.startswith("ppt/slides/slide") and n.endswith(".xml") for n in names) == len(deck["files"]) == 2
    assert "Three &lt;time&gt; points &amp; more" in slide, "the heading must be text that can be edited"
    assert "Day 1" in note and "Day 9" in note, "the notes say what each graph compared"
    assert Path(deck["pptx"]).parent == Path(deck["folder"]) and len(deck["paper"]) == 6
    for f in deck["paper"]:
        head = Path(f).read_bytes()[:400]
        assert head.startswith(b"%PDF") if f.endswith(".pdf") else b"<svg" in head, f
    assert "<text" in Path(deck["paper"][1]).read_text(encoding="utf-8"), "text in an SVG must stay text"
    again = engine.slides(ser["figures"], [1], 1, False, "", False, False)
    assert "pptx" not in again and not list(Path(again["folder"]).glob("*.pptx")), "an old PowerPoint file must not linger"
    print(f"  real folder: start left out on {len(recs)} recordings; plates, before/after and a series compared; "
          "slide pictures, a PowerPoint file and PDF/SVG figures made")


def test_hints_methods_plan():
    """Wells that stand out, the methods text, and how many plates: on made-up numbers."""
    import openpyxl
    import methods_text
    import plan
    import wellcheck
    # ── wells that stand out from the rest of their plate ──
    usual = {"cells": 200, "contrast": 3.0, "flash": 0.40, "drop": 0.02, "first_burst": 40.0, "seconds": 180.0}
    facts = {f"B{k:02d}": {**usual, "contrast": 3.0 + 0.02 * k, "cells": 200 + 3 * k, "flash": 0.40 + 0.004 * k} for k in range(2, 10)}
    assert wellcheck.judge(facts) == {}, "an even plate must give no hint"
    facts["C02"] = {**usual, "contrast": 1.3}
    facts["C03"] = {**usual, "cells": 12}
    facts["C04"] = {**usual, "flash": 0.11}
    facts["C05"] = {**usual, "first_burst": 1.0, "drop": 0.25}
    facts["C06"] = {**usual, "contrast": 2.7, "cells": 150, "flash": 0.33, "first_burst": 1.0, "drop": 0.03}   # a little lower: no hint
    facts["C07"] = {**usual, "first_burst": 1.0, "drop": 0.25, "seconds": 60.0}                                  # too short to judge
    facts["C08"] = {k: None for k in usual}                                                                      # nothing known
    got = {rid: [x["kind"] for x in hints] for rid, hints in wellcheck.judge(facts).items()}
    assert got == {"C02": ["haze"], "C03": ["few"], "C04": ["small"], "C05": ["fade"]}, got
    words = wellcheck.judge(facts)
    assert "1.30 times" in words["C02"][0]["words"] and "Far fewer cells" in words["C03"][0]["words"]
    assert "25% dimmer" in words["C05"][0]["words"] and "1 second after" in words["C05"][0]["words"]
    few = {k: v for k, v in list(facts.items())[:4]}
    few["C02"] = {**usual, "contrast": 1.0}
    assert "C02" not in wellcheck.judge(few), "with fewer than six recordings nothing can stand out"
    sparse = {f"B{k:02d}": {**usual, "cells": 8} for k in range(2, 10)}
    sparse["C02"] = {**usual, "cells": 1}
    assert wellcheck.judge(sparse) == {}, "on a plate with few cells everywhere, few cells is not a hint"
    # the same numbers read back from a recording's files
    plane0 = TMP / "hint plate" / "B02" / "suite2p" / "plane0"
    plane0.mkdir(parents=True)
    t = np.arange(1800) / 10.0
    cellF = 1000 * (1 + 0.3 * np.exp(-t / 5))[None, :] * np.ones((4, 1))
    np.save(plane0 / "F.npy", np.vstack([cellF, np.full((1, 1800), 5000.0)]).astype(np.float32))
    np.save(plane0 / "Fneu.npy", np.vstack([np.full((4, 1800), 400.0), np.full((1, 1800), 100.0)]).astype(np.float32))
    np.save(plane0 / "iscell.npy", np.array([[1, 1]] * 4 + [[0, 0]], float))
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Summary"
    for row in [("Section", "Metric", "Value"), ("Recording", "fps", 10.0), ("Recording", "duration_min", 3.0),
                ("Recording", "n_cells_analyzed", 4), ("Event amplitude (active,dF/F0)", "median", 0.31),
                ("Parameters", "sttc_window_sec", 0.5)]:
        ws.append(row)
    ws = wb.create_sheet("Group Events (bursts)")
    for row in [("event", "time_seconds", "fraction"), (1, 12.5, 0.5), (2, 0.4, 0.9)]:
        ws.append(row)
    ws = wb.create_sheet("Provenance")
    for row in [("field", "value"), ("template_sha256_12", "abc")]:
        ws.append(row)
    book = plane0 / "B02_metrics.xlsx"
    wb.save(book)
    f = engine.check_facts(book)
    assert f["cells"] == 4 and f["flash"] == 0.31 and f["first_burst"] == 0.4 and abs(f["seconds"] - 180) < 1e-6, f
    mean_first = float(np.mean(1 + 0.3 * np.exp(-t / 5)))
    assert abs(f["contrast"] - 1000 * mean_first / 400) < 0.01, f                # the one that is not a cell is left out
    assert 0.18 < f["drop"] < 0.21, f                                            # 1.25 one second in, 1.00 after 25 s
    assert engine.book_tables(book)["prov"]["template_sha256_12"] == "abc"
    wb = openpyxl.Workbook(); wb.active.title = "Other"; wb.save(plane0 / "bare.xlsx")
    bare = engine.check_facts(plane0 / "bare.xlsx")                               # an older workbook: nothing known, no crash
    assert bare["cells"] is None and bare["first_burst"] is None and bare["drop"] is None

    # ── how many plates ──
    assert abs(plan.power(1.0, 10) - 0.803) < 0.002 and abs(plan.power(1.0, 17, "wells") - 0.807) < 0.002
    assert plan.needed(1.0) == 10 and plan.needed(1.0, "wells") == 17 and plan.needed(0.5) == 34
    assert plan.needed(0.05) is None and plan.needed(0) is None and plan.needed(50) == plan.FEWEST
    assert plan.power(0.0, 10) < 0.051 and plan.power(1.0, 1) == 0.0 and plan.power(-1.0, 10) == plan.power(1.0, 10)
    rng = np.random.default_rng(3)                                                # against a simulation
    from scipy import stats
    hit = np.mean(stats.ttest_1samp(rng.normal(1.2, 1, size=(20000, 6)), 0, axis=1).pvalue < 0.05)
    assert abs(hit - plan.power(1.2, 6)) < 0.015, (hit, plan.power(1.2, 6))
    r = plan.plan(0.2, 0.1, 2)
    assert r["need"] == 5 and r["cautious"] == 11 and r["sd_upper"] > 0.2 and len(r["curve"]) == plan.CURVE_TO - 1
    assert plan.plan(0.2, 0.1, 2, aim=0.1)["need"] > r["need"]                    # a smaller difference takes more plates
    assert "no difference" in plan.plan(0, 0.1, 2)["why"] and "no spread" in plan.plan(0.2, 0, 2)["why"]
    assert "two plates" in plan.plan(0.2, None, 0)["why"] and "one well" in plan.plan(0.2, None, 0, "wells")["why"]
    sd, df = plan.pooled_sd([1, 2, 3], [4, 5, 6])
    assert abs(sd - 1.0) < 1e-9 and df == 4 and plan.pooled_sd([1], [2]) == (None, 0)
    own = engine.plan("own", own={"diff": "0.2", "sd": "0.15"})
    assert own["rows"][0]["need"] == 7 and own["rows"][0]["cautious"] is None and own["design"] == "plates"
    assert engine.plan("own", own={"diff": 0.2, "sd": 0.15, "design": "wells"})["rows"][0]["need"] == 10
    for bad in (lambda: engine.plan("own", own={"diff": 0, "sd": 1}), lambda: engine.plan("plates", str(TMP / "nowhere")),
                lambda: engine.plan("wells", str(TMP / "nowhere.xlsx")), lambda: engine.plan("other")):
        try:
            bad()
            raise AssertionError("a plan from nothing must be refused")
        except engine.Problem:
            pass
    info = engine.plan_info()
    assert info["power"] == 0.8 and info["alpha"] == 0.05 and isinstance(info["plates"], list) and isinstance(info["wells"], list)

    # ── the methods text: only what was found is written ──
    base = {"version": "9.9.9", "n_rec": 8, "n_wells": 2, "per_well": [4], "fps": {10.0}, "minutes": {3.0},
            "um_per_px": {1.366}, "trimmed_s": None, "dark_frames": 0, "dark_max": 0,
            "det": {"cellpose_model": {"cpsam"}, "img": {"meanImg"}, "diameter_px": {12.0}, "diameter_um": {16.4},
                    "cellprob_threshold": {0.0}, "flow_threshold": {0.4}},
            "min_diameter_um": {8.0}, "px_from_file": True, "neuropil": {0.7}, "f0_percentile": {8.0}, "short": False,
            "event_sources": {"CASCADE discrete spikes (calibrated)"},
            "cascade": {"model": {"GC8s_EXC_45Hz_smoothing50ms"}, "rate": {45.0}, "input_fps": {10.0}, "resampled": True},
            "threshold_std": {3.0}, "sttc_window": {0.5}, "sttc_min_events": {5}, "boot": {2000}, "coactivity_window": {1.0},
            "consts": {"n_sttc_shuffles": 500, "n_network_shuffles": 200, "network_sig_percentile": 99},
            "versions": {"suite2p": "1.0.0.1", "cellpose": None}, "clumping": None, "min_active": 5,
            "comparison": {"names": ["WT", "KCNT1"], "counts": [3, 4], "only": None, "left_out": {"B03": "out of focus"}},
            "sensor": "jGCaMP8s"}
    m = methods_text.compose(base)
    text = m["text"]
    for want in ("CaDence 9.9.9", "(8 movies from 2 wells, 4 places per well; 3 min each at 10 frames per second, 1.366 µm per pixel)",
                 "Suite2p 1.0.0.1 (Pachitariu", "Cellpose, model cpsam", "12 pixels (16.4 µm)", "at least 8 µm",
                 "neuropil coefficient 0.7", "8th percentile", "GC8s_EXC_45Hz_smoothing50ms", "resampled from 10 Hz",
                 "calibrated discrete-spike method", "±0.5 s", "at least 5 events", "(500 surrogates)", "(2000 times)",
                 "99th percentile of the peaks in 200 surrogates", "WT (n = 3) and KCNT1 (n = 4) wells", "Welch's",
                 "B03 (out of focus)", "at least 5 active cells", "doi:10.1038/s41593-021-00895-5", "doi:10.1101/2025.04.28.651001"):
        assert want in text, want
    assert "clump" not in text and "first" not in text.split("References")[0].split("Each movie")[0]
    assert not m["notes"] and any("jGCaMP8s" in x for x in m["fill"]) and len(m["fill"]) == 3
    assert methods_text.spell({1.0, 2.5}) == "1 to 2.5" and methods_text.spell({"a", "b"}) == "a or b" and methods_text.spell([]) == ""
    other = {**base, "consts": {}, "cascade": None, "event_sources": {"dF/F0 peaks"}, "comparison": None, "n_wells": None,
             "per_well": [], "trimmed_s": 20.0, "dark_frames": 2, "dark_max": 3, "sensor": "Fluo-4",
             "det": {**base["det"], "cellpose_model": {"cyto3"}, "diameter_px": {12.0, 24.0}},
             "clumping": {"version": 1, "settings": dict(background_window_um=150, background_percentile=20, presmooth_um=1.4,
                          bright_noise_multiple=3.0, density_sigma_um=10.0, clump_density=0.30, min_clump_area_um2=1500.0)}}
    m = methods_text.compose(other)
    text = m["text"]
    assert "surrogates)" not in text and "CASCADE" not in text and "Welch" not in text and "651001" not in text
    for want in ("without the first 20 s", "In 2 movies, up to 3 dark final frames", "3 standard deviations", "12 to 24 pixels",
                 "1500 µm²", "30% of the pixels", "version 1"):
        assert want in text, want
    assert any("same cell settings" in x for x in m["notes"]) and any("Compare my groups" in x for x in m["fill"])
    mixed = methods_text.compose({**base, "event_sources": {"CASCADE discrete spikes (calibrated)", "dF/F0 peaks"}})
    assert any("cannot be compared" in x for x in mixed["notes"])
    sha, consts = engine.template_constants()
    assert len(sha) == 12 and consts["n_sttc_shuffles"] > 0 and consts["n_network_shuffles"] > 0 and consts["network_sig_percentile"] > 50
    import server
    assert {"suspects", "methods", "plan_info", "plan"} <= set(server.CALLS)


def test_windows_program():
    """The Windows window program (app/windows). Its windows can only be tried on Windows;
    this checks what can be checked anywhere, and more where Mono's C# compiler is installed."""
    import shutil
    import zipfile
    # Every file the screens need must be one git ships: the builds pack what git lists, and
    # an ignore rule once left the icon out of every download.
    if (REPO / ".git").exists() and shutil.which("git"):
        listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "app/web"],
                                cwd=REPO, capture_output=True, text=True).stdout.split()
        on_disk = sorted("app/web/" + f.name for f in (REPO / "app" / "web").iterdir() if f.is_file() and f.name != ".DS_Store")
        assert sorted(listed) == on_disk, f"not shipped: {sorted(set(on_disk) - set(listed))}"
        print("  every file of the screens is one the downloads carry")
    win = REPO / "app" / "windows"
    plain = lambda b: all(c in (9, 10, 13) or 32 <= c < 127 for c in b)
    # Windows' built-in compiler and PowerShell 5.1 misread anything but plain ASCII.
    for f in (win / "Launcher.cs", win / "build_windows.ps1", REPO / "install" / "install_windows.ps1"):
        assert plain(f.read_bytes()), f"{f.name} must stay plain ASCII"
    for f in (win / "build_windows.bat", REPO / "INSTALL_WINDOWS.bat"):
        raw = f.read_bytes()
        assert plain(raw) and b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), f"{f.name} needs CRLF line ends"
    assert (win / "icon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
    # The setup window draws its progress from the installer's own lines: keep that wording.
    ps1 = (REPO / "install" / "install_windows.ps1").read_text(encoding="ascii")
    for n in range(1, 8):
        assert f"Step '{n}/7 " in ps1, f"the installer no longer prints step {n}/7"
    for words in ('Write-Host "==> $msg"', 'Write-Host "  building $name ..."', "STOPPED: $msg",
                  "INSTALLATION COMPLETE", "Installing into: $Base", "$env:CNP_BASE", "$env:CNP_APP_EXE"):
        assert words in ps1, f"the installer lost a line the Windows app reads: {words}"
    for name in ("suite2p", "cascade", "analysis", "gui"):
        assert f"Build-Env '{name}'" in ps1 and f'"{name}"' in (win / "Launcher.cs").read_text()

    mcs, mono = shutil.which("mcs"), shutil.which("mono")
    if not (mcs and mono):
        print("  (no Mono here: the Windows program was not compiled)")
        return
    work = Path(tempfile.mkdtemp(prefix="win_", dir=TMP))
    with zipfile.ZipFile(work / "code.zip", "w") as z:
        z.writestr("app/server.py", "print('hello')\n")
        z.writestr("gui/settings.local.json", "{}")
        z.writestr("tools/new_tool.py", "pass\n")
    (work / "build.txt").write_text("9.9.9.test")
    exe = work / "app.exe"
    r = subprocess.run([mcs, "-langversion:5", "-target:winexe", f"-out:{exe}",
                        "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll", "-r:System.IO.Compression.dll",
                        "-r:System.Web.Extensions.dll", "-r:System.Management.dll",
                        f"-resource:{work / 'code.zip'},code.zip", f"-resource:{work / 'build.txt'},build.txt",
                        str(win / "Launcher.cs")], capture_output=True, text=True)
    assert r.returncode == 0 and "warning" not in (r.stdout + r.stderr).lower(), r.stdout + r.stderr
    run = lambda *a: subprocess.run([mono, str(exe), *a], capture_output=True, text=True, timeout=120)

    # Unpacking: new files arrive, a person's own settings survive, an old file goes.
    code = work / "code"
    for sub in ("gui", "tools", "app"):
        (code / sub).mkdir(parents=True)
    (code / "app" / "server.py").write_text("an older version")
    (code / "gui" / "settings.local.json").write_text('{"mine": 1}')
    (code / "tools" / "old_tool.py").write_text("old")
    r = run("--extract", str(code), "--mirror")
    assert r.returncode == 0 and "2 files, build 9.9.9.test" in r.stdout, r.stdout + r.stderr
    assert (code / "app" / "server.py").read_text() == "print('hello')\n"
    assert (code / "gui" / "settings.local.json").read_text() == '{"mine": 1}'
    assert not (code / "tools" / "old_tool.py").exists() and (code / "tools" / "new_tool.py").exists()

    # ... but a folder that is not this program's own is never tidied.
    other = work / "someone elses folder"
    other.mkdir()
    (other / "thesis.docx").write_text("precious")
    r = run("--extract", str(other), "--mirror")
    assert r.returncode == 0 and (other / "thesis.docx").read_text() == "precious"

    # The progress reader, on the lines the Windows installer prints.
    good = ["Installing into: C:\\CaDence"] + [f"==> {n}/7  step" for n in range(1, 4)] + \
           ["  building suite2p ...", "  building gui ..."] + [f"==> {n}/7  step" for n in range(4, 8)]
    (work / "ok.log").write_text("\r\n".join(good + ["INSTALLATION COMPLETE - self-test PASSED."]) + "\r\n")
    (work / "bad.log").write_text("\r\n".join(good[:5] + ["  STOPPED: Could not build the suite2p environment."]) + "\r\n")
    r = run("--parse-log", str(work / "ok.log"))
    assert r.returncode == 0 and "COMPLETE" in r.stdout and "into: C:\\CaDence" in r.stdout, r.stdout
    shown = [float(l.split()[2].rstrip("%")) for l in r.stdout.splitlines() if l.startswith("step")]
    assert shown == sorted(shown) and shown[-1] == 100.0, shown          # the bar never goes back
    r = run("--parse-log", str(work / "bad.log"))
    assert r.returncode == 2 and "STOPPED: Could not build the suite2p environment." in r.stdout, r.stdout

    # With a real install at hand: start the app's server from it and talk to it.
    base = os.environ.get("CNP_CONDA_BASE")
    if base and (Path(base) / "envs" / "gui" / ".cnp_ok").is_file():
        home = work / "install"
        home.mkdir()
        (home / "conda").symlink_to(base)
        with zipfile.ZipFile(work / "full.zip", "w") as z:
            for f in sorted(REPO.rglob("*")):
                rel = f.relative_to(REPO).as_posix()
                if f.is_file() and not rel.startswith((".git/", "dist/")) and "__pycache__" not in rel:
                    z.write(f, rel)
        subprocess.run([mcs, "-langversion:5", "-target:winexe", f"-out:{exe}",
                        "-r:System.Windows.Forms.dll", "-r:System.Drawing.dll", "-r:System.IO.Compression.dll",
                        "-r:System.Web.Extensions.dll", "-r:System.Management.dll",
                        f"-resource:{work / 'full.zip'},code.zip", f"-resource:{work / 'build.txt'},build.txt",
                        str(win / "Launcher.cs")], check=True, capture_output=True)
        r = subprocess.run([mono, str(exe), "--check"], capture_output=True, text=True, timeout=180,
                           env=dict(os.environ, CNP_BASE=str(home)))
        assert r.returncode == 0 and "CHECK PASSED" in r.stdout, r.stdout + r.stderr
        assert "CHECK PASSED" in (home / "app_check.txt").read_text()
        print("  the Windows program started the app's server from the install and stopped it")


def test_real_folder():
    """Only with CNP_APP_TEST_FOLDER: every analyzed recording opens, and its numbers agree."""
    recs = [r for r in engine.recordings(REAL_FOLDER)["recordings"] if r["analyzed"]]
    assert recs, "no analyzed recording in CNP_APP_TEST_FOLDER"
    for r in recs:
        cells = engine.cells(REAL_FOLDER, r["id"])
        assert cells["cells"] and all(len(c["edges"]) % 4 == 0 and c["edges"] for c in cells["cells"])
        assert engine.picture(REAL_FOLDER, r["id"]).startswith(b"\x89PNG")
        fire = engine.firings(REAL_FOLDER, r["id"])
        assert fire["exact"], f"{r['id']}: firing times do not agree with the workbook"
        some = cells["cells"][0]
        tr = engine.trace(REAL_FOLDER, r["id"], some["roi"])
        assert len(tr["dff"]) > 10 and len(tr["times"]) == some["firings"], r["id"]
        pairs = engine.pairs(REAL_FOLDER, r["id"])
        assert pairs["exact"], f"{r['id']}: pair scores do not agree with the workbook"
        assert all(a != b and 0.2 <= sc <= 1 for a, b, sc in pairs["pairs"])
        assert isinstance(r.get("warnings"), list)
    for _ in range(600):          # the small movie copy of the first recording
        st = engine.movie_prepare(REAL_FOLDER, recs[0]["id"])
        if st["state"] == "ready":
            break
        time.sleep(0.2)
    assert st["state"] == "ready" and engine.movie_bytes(REAL_FOLDER, recs[0]["id"])[:7] == b"CNPMOV1"
    import webbrowser
    webbrowser.open = lambda url: True
    made = Path(engine.report(REAL_FOLDER)["path"])
    assert made.is_file() and recs[0]["id"] in made.read_text(encoding="utf-8")
    print(f"  real folder: {len(recs)} recordings agree with their workbooks (firings and pairs)")

    # Clumping and a comparison with two labels, on a copy (so the folder's own plate map is left alone).
    import shutil
    import openpyxl
    copy = TMP / Path(REAL_FOLDER).name
    shutil.copytree(REAL_FOLDER, copy, ignore=shutil.ignore_patterns(
        "*.tif", "*.tiff", "*.bin", "RESULTS", "viewer_*", "suite2p_previous_*"))
    engine.remember_folder(copy)
    clump = engine.clumping(str(copy))
    measured = [rid for rid, c in clump["recordings"].items() if c["mask"]]
    assert measured, "no recording could be measured for clumping"
    for rid in measured:
        c = clump["recordings"][rid]
        assert engine.png_file(c["mask"]).startswith(b"\x89PNG") and engine.png_file(c["overlay"]).startswith(b"\x89PNG")
        assert not c["used"] or 0 <= c["clumped"] <= 100, (rid, c)
    stamp = (engine.clump_dir(copy) / "clumping.json").stat().st_mtime
    assert engine.clumping(str(copy)) == clump and (engine.clump_dir(copy) / "clumping.json").stat().st_mtime == stamp
    info = engine.compare_info(str(copy))
    if info["kind"] != "wells" or len(info["rows"]) < 2 or len(info["cols"]) < 2:
        print(f"  real folder: clumping measured on {len(measured)} recordings (too few wells to try a comparison)")
        return
    by_row = {f"row {r}": [w for w in info["wells"] if w[0] == r] for r in info["rows"][:2]}
    half = info["cols"][: max(1, len(info["cols"]) - 1)]
    layers = [{"name": "Genotype", "groups": by_row},
              {"name": "Coating", "groups": {"first": [w for w in info["wells"] if w[1:] in half],
                                             "last": [w for w in info["wells"] if w[1:] not in half]}}]
    res = engine.compare(str(copy), None, layers, "Genotype", None, {"filmed": "2026-01-02", "notes": "a test"})
    book = Path(res["workbook"])
    assert book == engine.comparison_files(copy, "wells") and res["graphs"] and res["clump_graphs"] and res["clumping"], res["warnings"]
    assert not set(g["file"] for g in res["clump_graphs"]) & set(g["file"] for g in res["graphs"] + res["more_graphs"])
    wb = openpyxl.load_workbook(book)
    firsts = [str(r[0].value) for r in wb["Key Numbers"].iter_rows() if r[0].value]
    assert any(x.startswith("Clumped (%") for x in firsts) and any(x.startswith("Percent active") for x in firsts)
    notes = {str(r[0].value): str(r[1].value) for r in wb["Notes"].iter_rows() if r[0].value}
    assert notes["Compared by"] == "Genotype" and "Plate map: Coating" in notes and notes["Plate: filmed on"] == "2026-01-02"
    again = engine.compare(str(copy), None, None, "Genotype", None)              # a rerun keeps the clumping rows
    firsts2 = [str(r[0].value) for r in openpyxl.load_workbook(again["workbook"])["Key Numbers"].iter_rows() if r[0].value]
    assert firsts2 == firsts
    part = engine.compare(str(copy), None, None, "Genotype", {"layer": "Coating", "value": "first"})
    assert Path(part["workbook"]).parent.parent.name == "comparisons" and Path(part["workbook"]) != book and book.is_file()
    assert part["counts"] == [len(half)] * 2 and part["only"] == {"layer": "Coating", "value": "first"}
    info = engine.compare_info(str(copy))
    assert set(info["results"]) == {"Genotype", "Genotype | Coating = first"} and info["by"] == "Genotype"
    assert info["plate"]["notes"] == "a test" and info["result"]["key"] == "Genotype | Coating = first"
    others = [m_["path"] for m_ in engine.other_maps(REAL_FOLDER)]
    assert str(copy) in others and str(engine.clean_path(REAL_FOLDER)) not in others, others
    old = engine.compare(str(copy), {"a": by_row[f"row {info['rows'][0]}"], "b": by_row[f"row {info['rows'][1]}"]})
    assert old["names"] == ["a", "b"] and old["by"] == "Genotype"                # the older call still works
    page = Path(engine.report(str(copy))["path"]).read_text(encoding="utf-8")
    assert "What is in each well" in page and "How clumped the cells are" in page and "Cells in clumps" in page
    # A well left out on purpose: gone from the comparison, named in the notes, still in the map.
    gone = by_row[f"row {info['rows'][0]}"][0]
    if all(len(ws) >= 2 for ws in by_row.values()):
        less = engine.compare(str(copy), None, layers, "Genotype", None, None, {gone: "out of focus"})
        assert less["counts"] == [len(by_row[f"row {info['rows'][0]}"]) - 1, len(by_row[f"row {info['rows'][1]}"])]
        assert less["excluded"] == {gone: "out of focus"}
        wb = openpyxl.load_workbook(less["workbook"])
        assert gone not in [c.value for c in wb["Key Numbers"][2]], "a left-out well must not be in the table"
        notes = {str(r[0].value): str(r[1].value) for r in wb["Notes"].iter_rows() if r[0].value}
        assert f"{gone} (out of focus)" in notes["Left out on purpose"]
        summ = engine.plate_summary(copy)
        assert summ["excluded"] == {gone: "out of focus"} and engine.compare_info(str(copy))["excluded"] == {gone: "out of focus"}
        assert gone not in [w for ws in engine._groups_of(summ, "Genotype", None).values() for w in ws]
        assert gone in engine.load_map(copy, "wells")["layers"][0]["groups"][f"row {info['rows'][0]}"]
        assert "Left out of every comparison on purpose" in Path(engine.report(str(copy))["path"]).read_text(encoding="utf-8")
        try:
            engine.compare(str(copy), None, layers, "Genotype", None, None,
                           {w: "x" for w in by_row[f"row {info['rows'][0]}"]})
            raise AssertionError("a comparison with one group emptied must be refused")
        except engine.Problem:
            pass
        back = engine.compare(str(copy), None, layers, "Genotype", None, None, {})
        assert back["excluded"] == {} and back["counts"] == [len(ws) for ws in by_row.values()]
    print(f"  real folder: clumping on {len(measured)} recordings; comparisons by label and within one group; a well left out")
    # Hints, the methods text and a plan, from the real files of this copy.
    sus = engine.suspects(str(copy))
    assert sus["judged"] == len(recs) and set(sus["recordings"]) <= {r["id"] for r in recs}, sus
    one = engine.check_facts(engine.plate_books(copy)[recs[0]["id"]])
    assert one["cells"] and one["contrast"] and one["seconds"], one
    meth = engine.methods(str(copy))
    saved = Path(meth["file"]).read_text(encoding="utf-8")
    assert meth["text"] in saved and "To add by hand" in saved and Path(meth["file"]).parent.name == "RESULTS"
    for want in ("CaDence ", "Suite2p", "at least 8", "spike time tiling coefficient", "Welch's", "References"):
        assert want in meth["text"], want
    mine = [w for w in engine.plan_info()["wells"] if w["id"].startswith(str(copy))]
    assert mine, "the comparison just made must be offered for planning"
    pl = engine.plan("wells", mine[0]["id"])
    assert pl["rows"] and pl["rows"][0]["headline"] and all(("need" in r and "curve" in r) for r in pl["rows"])
    print(f"  real folder: hints read for {sus['judged']} recordings ({len(sus['recordings'])} stand out); methods text written; a plan made")
    real_extras(copy)


if __name__ == "__main__":
    tests = [test_check_and_progress, test_outline, test_groups_and_paths, test_plate_map, test_clumping,
             test_start_left_out, test_suggest_seconds, test_paired_and_slides, test_hints_methods_plan,
             test_server, test_movie, test_cautions_pictures_report_queue, test_windows_program]
    if REAL_FOLDER:
        tests.append(test_real_folder)
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\nALL {len(tests)} APP TESTS PASSED" + ("" if REAL_FOLDER else "  (real-folder check not run)"))

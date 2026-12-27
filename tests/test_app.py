"""The app (app/): its logic and its local server, without real data and without a network.

Run with the `gui` environment's Python:   python tests/test_app.py
Covers: reading the folder check and a run's log into words, the outline of a cell, group
names, which files the app may show, and that the server answers only this computer and
only the window that holds the key.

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


if __name__ == "__main__":
    tests = [test_check_and_progress, test_outline, test_groups_and_paths, test_server, test_movie,
             test_cautions_pictures_report_queue, test_windows_program]
    if REAL_FOLDER:
        tests.append(test_real_folder)
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\nALL {len(tests)} APP TESTS PASSED" + ("" if REAL_FOLDER else "  (real-folder check not run)"))

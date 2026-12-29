"""Tests for the freeze watcher in batch_suite2p.py (stage 1 restarts a recording that
hangs). Touches NO real recording and does not need Suite2p: the "worker" is a small
pretend program written to a temporary folder, which freezes, works or dies on demand.
Expected outcomes are fixed in the asserts beforehand.

    python tests/test_stage1_freeze.py        # any env with numpy; prints ALL PASSED or raises
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# lab repo: scripts at the top; iNeuron-NetSync: scripts in tools/. Same file in both.
sys.path[:0] = [str(REPO / "tools"), str(REPO)]
import batch_suite2p as bs             # noqa: E402

BS_DIR = str(Path(bs.__file__).resolve().parent)

# A pretend worker that follows the same rules as the real one: it reads the lists the
# watcher hands it, reports each recording through bs.tell(), and "processes" three
# recordings A01-A03. What it does on a recording is chosen on the command line.
FAKE = r'''
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, {bs_dir!r})
import batch_suite2p as bs

root, mode = Path(sys.argv[1]), sys.argv[2]
bs.exit_if_watcher_gone()
skip = bs.env_list(bs.ENV_FINISHED) + bs.env_list(bs.ENV_GIVEN_UP)
log = root / "runs.txt"
ok = []
for rid in ("A01", "A02", "A03"):
    if rid in skip:
        continue
    out = root / rid
    plane0 = out / "suite2p" / "plane0"
    plane0.mkdir(parents=True, exist_ok=True)
    bs.tell(rid=rid, out=str(out), scratch=str(out), ok=ok)
    with open(log, "a") as f:
        f.write(rid + "\n")
    tries = sum(1 for line in log.read_text().split() if line == rid)
    if rid == "A02":
        if mode == "freeze-once" and tries == 1 or mode == "freeze-always":
            (plane0 / "data.bin").write_bytes(b"x" * 1000)      # half-written, then hang
            time.sleep(3600)
        if mode == "busy":                # working hard, writing nothing, saying nothing
            end = time.time() + float(sys.argv[3])
            while time.time() < end:
                sum(i * i for i in range(20000))
        if mode == "slow-disk":           # hardly any processor use, but data.bin grows
            end = time.time() + float(sys.argv[3])
            with open(plane0 / "data.bin", "ab") as f:
                while time.time() < end:
                    f.write(b"x" * 100); f.flush(); time.sleep(0.2)
    (plane0 / "F.npy").write_bytes(b"done")
    ok.append(rid)
    bs.tell(rid=None, ok=ok)
print("fake worker finished:", ok, flush=True)
'''


def fake_cmd(root, mode, *extra):
    script = root / "fake_worker.py"
    script.write_text(FAKE.format(bs_dir=BS_DIR))
    return [sys.executable, script, root, mode, *extra]


def runs(root):
    return (root / "runs.txt").read_text().split()


def test_freeze_once_is_restarted():
    with tempfile.TemporaryDirectory() as d:
        root, said = Path(d), []
        code = bs.supervise(fake_cmd(root, "freeze-once"), freeze_s=2, retries=2,
                            poll_s=0.25, say=said.append)
        assert code == 0, (code, said)
        # A01 once (not repeated after the restart), A02 twice, A03 once
        assert runs(root) == ["A01", "A02", "A02", "A03"], runs(root)
        for rid in ("A01", "A02", "A03"):
            assert (root / rid / "suite2p" / "plane0" / "F.npy").is_file(), rid
        frozen = list((root / "A02").glob("suite2p_frozen_*"))
        assert len(frozen) == 1, frozen
        assert not (frozen[0] / "plane0" / "data.bin").exists()   # half-written file removed
        assert not (root / "A02" / "suite2p" / "plane0" / "data.bin").exists()
        text = "\n".join(said)
        assert "FROZEN: A02" in text and "try 2 of 3" in text, text
        assert "restarted 1 time(s)" in text, text
    print("ok  a recording that freezes once is restarted and finishes")


def test_freeze_always_is_given_up():
    with tempfile.TemporaryDirectory() as d:
        root, said = Path(d), []
        code = bs.supervise(fake_cmd(root, "freeze-always"), freeze_s=1.5, retries=1,
                            poll_s=0.25, say=said.append)
        assert code == 1, (code, said)
        assert runs(root) == ["A01", "A02", "A02", "A03"], runs(root)   # 2 tries, then left out
        assert (root / "A01" / "suite2p" / "plane0" / "F.npy").is_file()
        assert (root / "A03" / "suite2p" / "plane0" / "F.npy").is_file()   # the others still ran
        assert not (root / "A02" / "suite2p").exists()
        assert len(list((root / "A02").glob("suite2p_frozen_*"))) == 2
        assert "FROZEN and left out: A02" in "\n".join(said), said
    print("ok  a recording that always freezes is left out; the others still run")


def test_working_quietly_is_not_stopped():
    with tempfile.TemporaryDirectory() as d:
        root, said = Path(d), []
        code = bs.supervise(fake_cmd(root, "busy", "6"), freeze_s=2, retries=2,
                            poll_s=0.25, say=said.append)
        assert code == 0 and said == [], (code, said)
        assert runs(root) == ["A01", "A02", "A03"], runs(root)
    print("ok  a worker using the processor for 3x the freeze time is left alone")


def test_slow_disk_is_not_stopped():
    with tempfile.TemporaryDirectory() as d:
        root, said = Path(d), []
        code = bs.supervise(fake_cmd(root, "slow-disk", "6"), freeze_s=2, retries=2,
                            poll_s=0.25, say=said.append)
        assert code == 0 and said == [], (code, said)
        assert runs(root) == ["A01", "A02", "A03"], runs(root)
    print("ok  a worker that is idle but still writing data.bin is left alone")


def test_exit_code_passes_through():
    with tempfile.TemporaryDirectory() as d:
        code = bs.supervise([sys.executable, "-c", "import sys; sys.exit(7)"],
                            freeze_s=5, retries=1, poll_s=0.25, say=lambda s: None)
        assert code == 7, code
    print("ok  the worker's own exit code is passed on")


def test_worker_stops_when_watcher_is_gone():
    # test -> "watcher" -> "worker". Kill the watcher; the worker must end by itself.
    # The worker holds this test's output pipe open, so the pipe closes when it is gone.
    worker = ("import sys, time; sys.path.insert(0, %r); import batch_suite2p as bs; "
              "bs.exit_if_watcher_gone(); print('up', flush=True); time.sleep(120)" % BS_DIR)
    watcher = ("import os, subprocess, sys, time; "
               "env = dict(os.environ, BATCH_SUITE2P_WATCHER=str(os.getpid())); "
               "subprocess.Popen([sys.executable, '-c', %r], env=env); time.sleep(120)" % worker)
    p = subprocess.Popen([sys.executable, "-c", watcher], stdout=subprocess.PIPE)
    assert p.stdout.readline().strip() == b"up"
    t0 = time.time()
    p.kill()
    p.wait(timeout=20)
    p.stdout.read()                       # returns once the worker has exited too
    assert time.time() - t0 < 20, time.time() - t0
    p.stdout.close()
    print("ok  the worker exits by itself when the watcher is gone")


def test_worker_input_is_left_alone():
    # The worker must get the same standard input as before (not a pipe from the
    # watcher): a thread reading such a pipe stops Suite2p from loading on Windows.
    with tempfile.TemporaryDirectory() as d:
        note = Path(d) / "stdin.txt"
        code = ("import os, sys; open(%r, 'w').write(str(os.fstat(0).st_ino) if os.name != 'nt' "
                "else 'nt')" % str(note))
        mine = str(os.fstat(0).st_ino) if os.name != "nt" else "nt"
        assert bs.supervise([sys.executable, "-c", code], freeze_s=5, retries=1,
                            poll_s=0.25, say=lambda s: None) == 0
        assert note.read_text() == mine, (note.read_text(), mine)
    print("ok  the worker keeps the standard input it always had")


def test_finished_recording_is_never_cleared():
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "B02"
        plane0 = out / "suite2p" / "plane0"
        plane0.mkdir(parents=True)
        (plane0 / "F.npy").write_bytes(b"real result")
        (plane0 / "data.bin").write_bytes(b"kept")
        assert bs.clear_frozen(out, out, "20260101-000000") == []
        assert (plane0 / "F.npy").read_bytes() == b"real result"
        assert (plane0 / "data.bin").read_bytes() == b"kept"
        # with a separate scratch disk: the scratch copy goes, the finished results stay
        scratch = Path(d) / "scratch" / "B02"
        (scratch / "suite2p" / "plane0").mkdir(parents=True)
        (scratch / "suite2p" / "plane0" / "data.bin").write_bytes(b"half")
        did = bs.clear_frozen(out, scratch, "20260101-000000")
        assert len(did) == 2 and (plane0 / "F.npy").is_file(), did
        assert not (scratch / "suite2p").exists()
        assert (scratch / "suite2p_frozen_20260101-000000" / "plane0").is_dir()
    print("ok  clearing after a freeze never touches a finished recording")


def test_processor_time_reading():
    assert bs.parse_ps_time("0:12.34") == 12.34
    assert bs.parse_ps_time("123:45.67") == 123 * 60 + 45.67
    assert bs.parse_ps_time("00:00:12") == 12
    assert bs.parse_ps_time("1-02:03:04") == 86400 + 2 * 3600 + 3 * 60 + 4
    assert bs.parse_ps_time("  ") is None
    a = bs.cpu_seconds(os.getpid())
    assert a is not None and a >= 0, a
    end = time.time() + 1.5
    while time.time() < end:
        sum(i * i for i in range(20000))
    b = bs.cpu_seconds(os.getpid())
    assert b - a >= 1.0, (a, b)                 # ~1.5 s of work must show up
    assert bs.cpu_seconds(2 ** 22 + 12345) is None or os.name == "nt"   # no such process
    print("ok  processor time of a running process is read correctly")


def test_lists_from_the_watcher():
    os.environ[bs.ENV_FINISHED] = json.dumps(["A01", "B02_s1"])
    assert bs.env_list(bs.ENV_FINISHED) == ["A01", "B02_s1"]
    os.environ[bs.ENV_FINISHED] = "not json"
    assert bs.env_list(bs.ENV_FINISHED) == []
    del os.environ[bs.ENV_FINISHED]
    assert bs.env_list(bs.ENV_FINISHED) == []
    bs.tell(rid="A01")                           # no watcher: must simply do nothing
    print("ok  the worker reads the watcher's lists, and runs fine without a watcher")


if __name__ == "__main__":
    test_processor_time_reading()
    test_lists_from_the_watcher()
    test_finished_recording_is_never_cleared()
    test_exit_code_passes_through()
    test_worker_stops_when_watcher_is_gone()
    test_worker_input_is_left_alone()
    test_working_quietly_is_not_stopped()
    test_slow_disk_is_not_stopped()
    test_freeze_once_is_restarted()
    test_freeze_always_is_given_up()
    print("\nALL PASSED")

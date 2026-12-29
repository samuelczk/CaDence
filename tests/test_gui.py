"""The program's page, clicked through without a browser (no real data, no network).

Run with the `gui` environment's Python:   python tests/test_gui.py
Covers what a newcomer meets: two choices, the example movies, choosing a sensor, the
folder check in words, naming groups by row/column/well, and that every page opens.
"""
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="cnp_gui_test_")).resolve()    # macOS: /var is a link
(TMP / "conda" / "envs").mkdir(parents=True)
os.environ["CNP_CONDA_BASE"] = str(TMP / "conda")      # looks like a one-click install
sys.dont_write_bytecode = True

from streamlit.testing.v1 import AppTest  # noqa: E402

import openpyxl  # noqa: E402

APP = str(REPO / "gui" / "app.py")
CHECK = """\
  B02           1800 frames  180.0s  10.000 Hz (TIF timestamps)         run
  C02_s1         600 frames   60.0s  10.000 Hz (TIF timestamps)         SKIP (done)  [2 parts joined]
  C02_s2         300 frames   30.0s  9.990 Hz (exposure header)         REDO (detection settings changed)
  odd_name       400 frames      ?  NO RATE -> pass --fps              run  cell 16 um = 11.7 px
"""


def start(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, at.exception
    return at


def words(at):
    return "\n".join(str(e.value) for kind in ("markdown", "caption", "success", "info", "warning",
                                               "error", "subheader") for e in getattr(at, kind))


def button(at, text):
    return next(b for b in at.button if text in b.label)


def fake_plate(name, rids):
    plate = TMP / name
    for rid in rids:
        p = plate / rid / "suite2p" / "plane0" / f"{rid}_metrics.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        openpyxl.Workbook().save(p)
    return plate


def helpers():
    """The page's own functions, taken from the script without drawing the page."""
    src = (REPO / "gui" / "app.py").read_text(encoding="utf-8")
    ns = {"__file__": APP, "__name__": "gui_helpers"}
    groups = src[src.index("# ── Compare my groups"):src.index("# ── Compare-recordings flow")]
    exec(compile(src[:src.index("# ── Page ─")] + groups, APP, "exec"), ns)
    return ns


def test_two_choices_and_advanced_hidden():
    at = start()
    labels = [b.label for b in at.button]
    assert any("Analyze my movies" in x for x in labels) and any("Compare my groups" in x for x in labels)
    assert not any("Suite2p" in x for x in labels), labels
    at.toggle(key="show_advanced").set_value(True).run()
    assert any("One Suite2p recording" in b.label for b in at.button)
    for label in ("One Suite2p recording", "Batch of Suite2p", "hand-picked", "Compare my groups"):
        button(at, label).click().run()
        assert not at.exception, (label, at.exception)
    print("PASS test_two_choices_and_advanced_hidden")


def test_example_movies_button():
    at = start()
    button(at, "Use the example movies").click().run()
    assert not at.exception, at.exception
    folder = TMP / "example plate"
    assert len(list(folder.glob("*.tif"))) == 6 and at.text_input(key="tif_folder").value == str(folder)
    assert "pretend movies" in words(at) and "Found 6" in words(at)
    assert at.radio(key="tif_ind").value == 0
    print("PASS test_example_movies_button")


def test_sensor_must_be_chosen():
    folder = TMP / "my plate"
    folder.mkdir(exist_ok=True)
    (folder / "a.tif").write_bytes(b"x")
    at = start(last_folder=str(folder))
    assert at.radio(key="tif_ind").value is None, "no sensor may be assumed"
    assert not any("Start the analysis" in b.label for b in at.button)
    at.radio(key="tif_ind").set_value(1).run()
    assert button(at, "Start the analysis").disabled, "Start must wait for the check"
    # coming back from the other page keeps the folder
    button(at, "Compare my groups").click().run()
    button(at, "Analyze my movies").click().run()
    assert at.text_input(key="tif_folder").value == str(folder)
    print("PASS test_sensor_must_be_chosen")


def test_check_is_understood():
    h = helpers()
    rows = h["parse_check"](CHECK)
    assert [r["id"] for r in rows] == ["B02", "C02_s1", "C02_s2", "odd_name"], rows
    assert rows[0]["fps"] == 10 and rows[0]["sec"] == 180 and rows[3]["fps"] is None, rows
    assert [r["todo"][:4] for r in rows] == ["run", "SKIP", "REDO", "run"], rows
    log = "# STAGE 1\n[1/4] B02  (x)\n[3/4] C02  (x)\n"
    frac, txt = h["run_progress"](log)
    assert abs(frac - 0.4) < 1e-9 and "C02 (3 of 4)" in txt
    # stage 1 restarted after a freeze: "[1/2]" must not move the bar back
    frac2, txt2 = h["run_progress"]("[1/3] B02  (x)\n[2/3] B03  (x)\n[1/2] B03  (x)\n")
    assert abs(frac2 - 0.8 / 3) < 1e-9 and "B03 (2 of 3)" in txt2, (frac2, txt2)
    assert h["run_progress"](log + "# STAGES 2-3 [2/4] B03\n")[0] > 0.8 and h["run_progress"]("") is None
    print("PASS test_check_is_understood")


def test_groups_are_tidied():
    t = helpers()["tidy_groups"]
    assert t({"02": "WT", "03": " wt ", "04": "", "05": "KCNT1"}) == {"WT": ["02", "03"], "KCNT1": ["05"]}
    assert t({"B": "a=b"}) == {"a b": ["B"]}, "'=' would break the command line"
    print("PASS test_groups_are_tidied")


def test_group_page_layouts():
    plate = fake_plate("quarters", [f"{w}_s{q}" for w in ("B02", "B03", "C02", "C03") for q in (1, 2)])
    at = start(page="groups", cmpg_folder=str(plate))
    assert "Found 4 wells" in words(at) and "each well counts once" in words(at), words(at)
    for layout, n in (("row", 2), ("col", 2), ("well", 4)):
        at.radio(key="cmpg_layout").set_value(layout).run()
        boxes = [t for t in at.text_input if (t.key or "").startswith(f"cmpg_{layout}_")]
        assert len(boxes) == n, (layout, [t.key for t in at.text_input])
    at.radio(key="cmpg_layout").set_value("row").run()
    for box, name in zip([t for t in at.text_input if t.key.startswith("cmpg_row_")], ("<b>x", "KO")):
        box.set_value(name)
    at.run()
    assert not at.exception and "&lt;b&gt;x" in words(at), "names must be shown as plain text"
    assert any(b.key == "cmpg_run" for b in at.button)
    print("PASS test_group_page_layouts")


def test_group_page_without_wells_or_results():
    at = start(page="groups", cmpg_folder=str(fake_plate("named", ["2167", "2169"])))
    assert "each recording counts as one sample" in words(at)
    empty = TMP / "empty"
    empty.mkdir(exist_ok=True)
    at = start(page="groups", cmpg_folder=str(empty))
    assert "no finished results" in words(at)
    button(at, "Analyze this folder").click().run()
    assert not at.exception and at.text_input(key="tif_folder").value == str(empty)
    print("PASS test_group_page_without_wells_or_results")


if __name__ == "__main__":
    import shutil
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
        print("\nALL GUI TESTS PASSED")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

"""Portable tests for pipeline.run_group (no real data, no network).

Run directly:   python tests/test_run_group.py
Or with pytest: pytest tests/test_run_group.py
"""
import os
import sys
import tempfile
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import json

from pipeline.run_group import (build_comparison, read_summary, GroupError, _guess_group,
                                _scan_workbooks)


def _make_metrics_workbook(path, *, pct_active, sttc_z, event_source="CASCADE discrete spikes (calibrated)"):
    """Write a minimal workbook with just the 'Summary' sheet the tool reads."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Section", "Metric", "Value"])
    ws.append(["Recording", "n_cells_analyzed", 100])
    ws.append(["Recording", "n_active_cells", int(pct_active)])
    ws.append(["Recording", "percent_active_cells", pct_active])
    ws.append(["Recording", "fps", 45])
    ws.append(["Recording", "duration_min", 1.0])
    ws.append(["Events", "event_signal_source", event_source])
    ws.append(["Events", "total_events_detected", 50])
    ws.append(["Synchrony - STTC (primary)", "STTC_z_vs_chance", sttc_z])
    wb.save(path)


def test_build_comparison_two_groups():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        a1, a2, a3 = d / "a1.xlsx", d / "a2.xlsx", d / "a3.xlsx"
        b1, b2, b3 = d / "b1.xlsx", d / "b2.xlsx", d / "b3.xlsx"
        _make_metrics_workbook(a1, pct_active=10, sttc_z=2.0)
        _make_metrics_workbook(a2, pct_active=20, sttc_z=4.0)
        _make_metrics_workbook(a3, pct_active=30, sttc_z=6.0)  # A mean %active = 20
        _make_metrics_workbook(b1, pct_active=40, sttc_z=8.0)
        _make_metrics_workbook(b2, pct_active=50, sttc_z=10.0)
        _make_metrics_workbook(b3, pct_active=60, sttc_z=12.0)  # B mean %active = 50

        items = [{"path": str(p), "group": "WT"} for p in (a1, a2, a3)] + \
                [{"path": str(p), "group": "KCNT1"} for p in (b1, b2, b3)]
        out = d / "cmp.xlsx"
        build_comparison(items, out)
        assert out.exists()

        wb = openpyxl.load_workbook(out, data_only=True)
        assert wb.sheetnames[:4] == ["Per recording", "By group", "Contrast", "How to read"]

        # Per recording: 6 data rows + 1 header
        assert wb["Per recording"].max_row == 7

        # By group: check WT/KCNT1 means for % active cells (20 and 50)
        by_group = {(r[0], r[1]): r for r in wb["By group"].iter_rows(values_only=True)}
        wt = by_group[("% active cells", "WT")]
        kc = by_group[("% active cells", "KCNT1")]
        assert wt[2] == 3 and abs(wt[3] - 20.0) < 1e-9, f"WT %active mean wrong: {wt}"
        assert kc[2] == 3 and abs(kc[3] - 50.0) < 1e-9, f"KCNT1 %active mean wrong: {kc}"

        # Contrast: difference (KCNT1 - WT) for % active = 30; a p-value is computed (n=3 each)
        contrast = list(wb["Contrast"].iter_rows(values_only=True))
        assert "Two-group contrast" in str(contrast[0][0])
        row = next(r for r in contrast if r[0] == "% active cells")
        assert abs(row[3] - 30.0) < 1e-9, f"contrast diff wrong: {row}"
        assert isinstance(row[4], (int, float)), f"expected a numeric p (n>=3/group): {row[4]}"
    print("PASS test_build_comparison_two_groups")


def test_mixed_event_source_warns():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        casc = d / "casc.xlsx"; dye = d / "dye.xlsx"
        _make_metrics_workbook(casc, pct_active=10, sttc_z=2.0,
                               event_source="CASCADE discrete spikes (calibrated)")
        _make_metrics_workbook(dye, pct_active=80, sttc_z=100.0, event_source="dF/F0")
        out = d / "cmp.xlsx"
        build_comparison([{"path": str(casc), "group": "g1"},
                          {"path": str(dye), "group": "g2"}], out)
        wb = openpyxl.load_workbook(out)
        how = "\n".join(str(r[0]) for r in wb["How to read"].iter_rows(values_only=True) if r and r[0])
        assert "WARNING" in how and "event sources are mixed" in how, how
    print("PASS test_mixed_event_source_warns")


def test_missing_summary_sheet_errors():
    with tempfile.TemporaryDirectory() as d:
        bad = Path(d) / "bad.xlsx"
        wb = openpyxl.Workbook(); wb.active.title = "NotSummary"; wb.save(bad)
        try:
            read_summary(bad)
        except GroupError:
            print("PASS test_missing_summary_sheet_errors")
            return
        raise AssertionError("expected GroupError for a workbook with no Summary sheet")


def test_scan_counts_each_recording_once():
    """analyze_folder keeps a workbook in plane0 AND a copy in RESULTS/; set-aside
    re-runs live in suite2p_previous_*/. A scan must return each recording once."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for rid in ("B05", "C04"):
            p0 = d / "plate" / rid / "suite2p" / "plane0"
            p0.mkdir(parents=True)
            _make_metrics_workbook(p0 / f"{rid}_metrics.xlsx", pct_active=10, sttc_z=2.0)
        old = d / "plate" / "B05" / "suite2p_previous_20261009-120000" / "plane0"
        old.mkdir(parents=True)
        _make_metrics_workbook(old / "B05_metrics.xlsx", pct_active=99, sttc_z=9.0)
        res = d / "plate" / "RESULTS"
        res.mkdir()
        _make_metrics_workbook(res / "B05_metrics.xlsx", pct_active=10, sttc_z=2.0)
        _make_metrics_workbook(res / "C04_metrics.xlsx", pct_active=10, sttc_z=2.0)
        found = _scan_workbooks(d)
        names = sorted(p.name for p in found)
        assert names == ["B05_metrics.xlsx", "C04_metrics.xlsx"], found
        assert all("suite2p_previous" not in str(p) for p in found), found
    print("PASS test_scan_counts_each_recording_once")


def test_mixed_detection_warns():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        items = []
        for rid, prof, diam in (("A", "Profile 10X", 12.0), ("B", "Profile 20X", 24.0)):
            p0 = d / rid / "suite2p" / "plane0"
            p0.mkdir(parents=True)
            _make_metrics_workbook(p0 / f"{rid}_metrics.xlsx", pct_active=10, sttc_z=2.0)
            (p0 / "detection_settings.json").write_text(json.dumps(
                {"profile": prof, "diameter_px": diam, "cellprob_threshold": 0.0,
                 "flow_threshold": 0.4, "img": "meanImg"}))
            items.append({"path": str(p0 / f"{rid}_metrics.xlsx"), "group": rid})
        out = d / "cmp.xlsx"
        build_comparison(items, out)
        wb = openpyxl.load_workbook(out)
        how = "\n".join(str(r[0]) for r in wb["How to read"].iter_rows(values_only=True) if r and r[0])
        assert "DIFFERENT cell-detection settings" in how and "Profile 20X" in how, how
        col = [c.value for c in wb["Per recording"][1]].index("Cell detection")
        assert [r[col] for r in wb["Per recording"].iter_rows(min_row=2, values_only=True)] == \
            ["Profile 10X", "Profile 20X"]
    print("PASS test_mixed_detection_warns")


def _make_current_workbook(path, *, cells, active, rate, z, excess, gated_cells, bursts,
                           biggest=0.5, fc_ok=True):
    """The Summary names today's pipeline really writes (event-gated STTC)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    gated, burst = "Synchrony - STTC (PRIMARY, event-gated)", "Network bursts"
    fc, asm = "Functional connectivity graph (FDR)", "Cell assemblies (PCA+MP+ICA)"
    for row in [("Section", "Metric", "Value"),
                ("Recording", "n_cells_analyzed", cells), ("Recording", "n_active_cells", active),
                ("Recording", "percent_active_cells", 100 * active / cells),
                ("Recording", "fps", 10), ("Recording", "duration_min", 3.0),
                ("Events", "event_signal_source", "CASCADE discrete spikes (calibrated)"),
                ("Events", "total_events_detected", active * 10),
                ("Event rate (active,/min)", "mean", rate),
                (gated, "STTC_z_gated", z), (gated, "STTC_excess_gated", excess),
                (gated, "mean_STTC_gated", excess),
                (gated, "n_cell_pairs_gated", gated_cells * (gated_cells - 1) / 2),
                ("Synchrony - STTC (all pairs, secondary)", "STTC_z_vs_chance", 999),
                (fc, "mean_degree", 7), (fc, "edge_density", 0.1), (fc, "edges_detectable_at_all", fc_ok),
                (asm, "n_cells_in_an_assembly", 0), (asm, "power_ok_T_gg_N", False),
                (burst, "n_bursts_shuffle_p99", bursts), (burst, "max_coactive_fraction", biggest),
                (burst, "fraction_cells_in_significant_bursts", 0.5)]:
        ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def _sheet_rows(path, sheet):
    rows = list(openpyxl.load_workbook(path)[sheet].iter_rows(values_only=True))
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def test_reads_todays_synchrony_names():
    """The primary synchrony is the event-gated one. (It was read under a retired name, so
    these rows came out empty.) Numbers a workbook calls unmeasurable must stay blank."""
    with tempfile.TemporaryDirectory() as d:
        wb = Path(d) / "B02_metrics.xlsx"
        _make_current_workbook(wb, cells=50, active=20, rate=6, z=12.5, excess=0.3,
                               gated_cells=10, bursts=4, fc_ok=False)
        out = Path(d) / "cmp.xlsx"
        build_comparison([{"path": str(wb), "group": "WT"}], out)
        r = _sheet_rows(out, "Per recording")[0]
        assert r["STTC z vs chance (primary)"] == 12.5 and r["STTC excess over chance"] == 0.3, r
        assert r["FC mean degree"] is None and r["Cells in assemblies"] is None, r
    print("PASS test_reads_todays_synchrony_names")


def _quarter_plate(d):
    """Well B02 in four quarters (one nearly silent), wells B03 and C02 in two."""
    mk = lambda rid, **k: _make_current_workbook(
        d / "plate" / rid / "suite2p" / "plane0" / f"{rid}_metrics.xlsx", **k)
    mk("B02_s1", cells=100, active=50, rate=10, z=10, excess=0.4, gated_cells=5, bursts=6)   # 10 pairs
    mk("B02_s2", cells=100, active=10, rate=4, z=20, excess=0.1, gated_cells=6, bursts=2)    # 15 pairs
    mk("B02_s3", cells=100, active=20, rate=7, z=30, excess=0.2, gated_cells=11, bursts=1)   # 55 pairs
    mk("B02_s4", cells=100, active=2, rate=1, z=99, excess=0.9, gated_cells=2, bursts=90, biggest=1.0)
    for rid in ("B03_s1", "B03_s2", "C02_s1", "C02_s2"):
        mk(rid, cells=10, active=5, rate=2, z=1, excess=0.0, gated_cells=5, bursts=0)
    return _scan_workbooks(d / "plate")


def test_quarters_of_a_well_count_once():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        books = _quarter_plate(d)
        assert len(books) == 8
        out = d / "cmp.xlsx"
        build_comparison([{"path": str(p), "group": "WT" if p.name[0] == "B" else "KO"}
                          for p in books], out)
        rows = {r["Well"]: r for r in _sheet_rows(out, "Per recording")}
        assert sorted(rows) == ["B02", "B03", "C02"], rows
        w = rows["B02"]
        near = lambda a, b: abs(a - b) < 1e-9
        assert w["Cells analyzed"] == 400 and w["Active cells"] == 82, w
        assert near(w["% active cells"], 20.5), w
        assert near(w["Event rate (active, /min)"], (50*10 + 10*4 + 20*7 + 2*1) / 82), w
        # synchrony and bursts: the 2-cell quarter is left out, the rest weighted by pairs
        assert near(w["STTC excess over chance"], (10*0.4 + 15*0.1 + 55*0.2) / 80), w
        assert near(w["Network bursts (sig.)"], 3.0) and w["Max coactive fraction"] == 0.5, w
        assert w["Quarters"].startswith("4 quarters pooled; 3 used"), w
        n = {r["Group"]: r["n"] for r in _sheet_rows(out, "By group") if r["Metric"] == "Cells analyzed"}
        assert n == {"WT": 2, "KO": 1}, f"n must be wells, not quarters: {n}"
    print("PASS test_quarters_of_a_well_count_once")


def test_quarters_split_between_groups_is_refused():
    with tempfile.TemporaryDirectory() as d:
        books = _quarter_plate(Path(d))
        try:
            build_comparison([{"path": str(p), "group": p.stem[4:6]} for p in books],
                             Path(d) / "cmp.xlsx")
        except GroupError as e:
            assert "same well" in str(e), e
            print("PASS test_quarters_split_between_groups_is_refused")
            return
        raise AssertionError("one well in two groups must be refused")


def test_same_well_on_two_plates_is_two_wells():
    with tempfile.TemporaryDirectory() as d:
        d, items = Path(d), []
        for plate in ("P1", "P2"):
            for q in ("B02_s1", "B02_s2"):
                p = d / plate / q / "suite2p" / "plane0" / f"{q}_metrics.xlsx"
                _make_current_workbook(p, cells=10, active=5, rate=2, z=1, excess=0.1,
                                       gated_cells=5, bursts=1)
                items.append({"path": str(p), "group": "WT"})
        out = d / "cmp.xlsx"
        build_comparison(items, out)
        assert [r["Well"] for r in _sheet_rows(out, "Per recording")] == ["P1 B02", "P2 B02"]
    print("PASS test_same_well_on_two_plates_is_two_wells")


def test_old_and_new_synchrony_are_not_mixed_silently():
    with tempfile.TemporaryDirectory() as d:
        a, b, out = Path(d) / "a.xlsx", Path(d) / "b.xlsx", Path(d) / "cmp.xlsx"
        _make_metrics_workbook(a, pct_active=10, sttc_z=2.0)
        _make_current_workbook(b, cells=50, active=20, rate=6, z=12.5, excess=0.3, gated_cells=10, bursts=4)
        build_comparison([{"path": str(a), "group": "x"}, {"path": str(b), "group": "y"}], out)
        how = "\n".join(str(r[0]) for r in openpyxl.load_workbook(out)["How to read"].iter_rows(values_only=True) if r[0])
        assert "different versions of the pipeline" in how, how
    print("PASS test_old_and_new_synchrony_are_not_mixed_silently")


def test_guess_group():
    assert _guess_group("x/SS9_KOLFs/2169_metrics.xlsx") == "jGCaMP8s"
    assert _guess_group("x/SS10_thing/6_metrics.xlsx") == "jGCaMP8f"
    assert _guess_group("x/Fluo4AM_y/1_metrics.xlsx") == "Fluo-4"
    assert _guess_group("x/random/rec.xlsx") == "ungrouped"
    print("PASS test_guess_group")


if __name__ == "__main__":
    test_build_comparison_two_groups()
    test_mixed_event_source_warns()
    test_missing_summary_sheet_errors()
    test_guess_group()
    test_scan_counts_each_recording_once()
    test_mixed_detection_warns()
    test_reads_todays_synchrony_names()
    test_quarters_of_a_well_count_once()
    test_quarters_split_between_groups_is_refused()
    test_same_well_on_two_plates_is_two_wells()
    test_old_and_new_synchrony_are_not_mixed_silently()
    print("\nALL run_group TESTS PASSED")

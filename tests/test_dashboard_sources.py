import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

import dashboard_api as dash


def test_distinct_sources_same_voyage():
    vessels = pd.DataFrame([
        {"Filename": "a.xlsx", "Vessel Name": "Ship", "Voyage": "1", "Berth": "A", "ATB": "2026-01-01", "Report Date": "2026-01-01", "Operator": "A"},
        {"Filename": "b.xlsx", "Vessel Name": "Ship", "Voyage": "1", "Berth": "B", "ATB": "2026-01-02", "Report Date": "2026-01-02", "Operator": "B"},
    ])
    qc = pd.DataFrame([
        {"Filename": "a.xlsx", "Vessel Name": "Ship", "Voyage": "1", "QC No.": "1", "Discharge Conts": 100},
        {"Filename": "b.xlsx", "Vessel Name": "Ship", "Voyage": "1", "QC No.": "2", "Discharge Conts": 70},
        {"Filename": "b.xlsx", "Vessel Name": "Ship", "Voyage": "1", "QC No.": "3", "Discharge Conts": 30},
    ])
    result = dash._build_vessels(vessels, qc)
    assert [(r['dis'], r['cranes']) for r in result] == [(100, 1), (100, 2)]
    cranes = qc.groupby('Filename')['QC No.'].nunique().to_dict()
    assert [b['cranes'] for b in dash._build_berths(vessels, cranes)] == [1, 2]
    cont = pd.DataFrame([
        {"Filename": f, "Vessel Name": "Ship", "Voyage": "1", "OperationType": "Imp", "Total Conts": 100, "Full_20": 100}
        for f in ('a.xlsx', 'b.xlsx')
    ])
    market = dash._build_market_stats(vessels, cont)
    assert [(m['Operator'], m['Report Date']) for m in market] == [('A', '2026-01-01'), ('B', '2026-01-02')]
    assert all('Filename' not in row for row in market)


@pytest.mark.parametrize('endpoint', ['/api/meta', '/api/data'])
def test_pending_recovery_and_blocked(tmp_path, monkeypatch, endpoint):
    monkeypatch.setenv('TDR_AUTH_DISABLED', 'true')
    monkeypatch.setattr(dash, 'DB_PATH', tmp_path / 'tdr_master.db')
    monkeypatch.setattr(dash, 'CSV_DIR', tmp_path / 'data_csv')
    pending = tmp_path / dash.PENDING
    pending.mkdir()
    calls = []
    def blocked(root):
        calls.append(root)
        raise OSError('busy')
    monkeypatch.setattr(dash, 'recover_pending', blocked)
    client = dash.app.test_client()
    assert client.get(endpoint).status_code == 503
    assert calls == [tmp_path]
    def recover(root):
        calls.append(root)
        pending.rmdir()
    monkeypatch.setattr(dash, 'recover_pending', recover)
    assert client.get(endpoint).status_code == 200
    assert calls == [tmp_path, tmp_path]


def test_same_crane_two_source_files_keep_their_own_totals():
    frame = pd.DataFrame([
        {"Filename": name, "Vessel Name": "Ship", "QC No.": "QC1", "Total Conts": total}
        for name, total in (("one.xlsx", 10), ("one.xlsx", 2), ("two.xlsx", 5))
    ])
    for build in (dash._build_qc, dash._build_qc_operator):
        assert sorted(r["tot"] for r in build(frame)) == [5, 12]


def test_browser_filter_keeps_one_report_across_detail_sets():
    if not shutil.which("node"):
        pytest.skip("Node is required for the browser data filter")
    vessels = pd.DataFrame([
        {"Filename": f"{i}.xlsx", "Vessel Name": "Same", "Voyage": "01", "Operator": f"Op{i}",
         "Berth": f"B{i}", "ATB": f"2026-01-0{i} 08:00:00", "ATD": f"2026-01-0{i} 12:00:00",
         "Report Date": f"2026-01-0{i}"} for i in (1, 2)
    ])
    rows = vessels.assign(**{
        "QC No.": "QC1", "Total Conts": [10, 30], "Start Time": "09:00",
        "End Time": "10:00", "Full_20": [10, 30], "OperationType": "Imp",
    })
    data = {
        "vessels": dash._build_vessels(vessels, rows),
        "qc": dash._build_qc(rows),
        "qcOperator": dash._build_qc_operator(rows),
        "qcTimeline": dash._build_qc_timeline(rows),
        "delays": dash._build_delays(rows),
        "market": dash._build_market_stats(vessels, rows),
        "berths": dash._build_berths(vessels, {}),
    }
    assert ".xlsx" not in json.dumps(data)
    script = (Path(__file__).parents[1] / "assets/dashboard.js").read_text(encoding="utf8")
    filters = (
        script[script.index("function reportKey("):script.index("function App()")]
        + script[script.index("  const vessels = useMemo"):script.index("  const marketStats = useMemo")]
        + script[script.index("  const qcOpData = useMemo"):script.index("  const filteredQcOp = useMemo")]
    )
    fixture = """
    const apiData=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const useMemo=fn=>fn(), fVessel="", fOp="", fDateTo="", fDateFrom="", fBerth="B2";
    """
    check = """
    console.log(JSON.stringify([vessels.length, qcData.map(q=>q.tot), qcOpData.map(q=>q.tot),
      delays.map(d=>d.id), qcTimeline[0].segs.length, marketData.map(m=>m['Total Conts']),
      berthStatus.filter(b=>b.vessel).map(b=>b.id)]));
    """
    result = subprocess.run(
        ["node", "-e", fixture + filters + check], input=json.dumps(data),
        capture_output=True, text=True, check=True, timeout=10,
    )
    assert json.loads(result.stdout) == [1, [30], [30], [2], 1, [30], ["B2"]]


def test_pending_csv_root_is_checked_when_db_is_elsewhere(tmp_path, monkeypatch):
    db = tmp_path / "db"
    csv = tmp_path / "csv"
    pending = csv / dash.PENDING
    pending.mkdir(parents=True)
    monkeypatch.setattr(dash, "DB_PATH", db / "tdr_master.db")
    monkeypatch.setattr(dash, "CSV_DIR", csv / "data_csv")
    monkeypatch.setattr(dash, "recover_pending", lambda root: (root / dash.PENDING).rmdir())
    assert dash._recover_reports()
    assert not pending.exists()


def test_partial_filename_metadata_does_not_fall_back_to_ambiguous_voyage():
    qc = pd.DataFrame([{"Vessel Name": "Ship", "Voyage": "001", "Total Conts": 100}])
    assert dash._sum_qc(qc, "Ship", "001", "Total Conts", "known.xlsx") == 0
    assert dash._sum_qc(qc, "Ship", "001", "Total Conts") == 100


def test_bad_hours_excluded_from_net_and_legacy_kpi(monkeypatch):
    import asyncio
    import api

    frame = pd.DataFrame([
        {"Filename": "a", "Operator": "A", "Net Working (hrs)": 5, "Gross Working (hrs)": 6,
         "Break time (hrs)": 1, "Grand Total Conts": 250, "Vessel Moves/Net Hour": 50},
        {"Filename": "b", "Operator": "A", "Net Working (hrs)": 106, "Gross Working (hrs)": 6,
         "Break time (hrs)": -100, "Grand Total Conts": 20, "Vessel Moves/Net Hour": 0},
        {"Filename": "c", "Operator": "B", "Net Working (hrs)": None, "Gross Working (hrs)": 6,
         "Break Check": "Check", "Grand Total Conts": 30, "Vessel Moves/Net Hour": None},
    ])
    clean = dash._mask_bad_net(frame)
    assert clean["Net Working (hrs)"].isna().tolist() == [False, True, True]
    assert clean["Vessel Moves/Net Hour"].isna().tolist() == [False, True, True]
    assert clean.loc[1, "Break Check"] and clean.loc[2, "Break Check"] == "Check"
    assert dash._build_operators(clean)[0]["nmh"] == 50
    monkeypatch.setattr(api, "_load_table_df", lambda *args: frame.copy())
    monkeypatch.setattr(api, "_history_warnings", lambda: [])
    result = asyncio.run(api.get_kpi_summary(45))
    assert result["total_vessels"] == 3 and result["eligible_vessels"] == 1
    assert result["avg_net_moves_h"] == 50 and result["below_kpi"] == 0
    assert result["kpi_achievement_rate"] == 100
    operators = asyncio.run(api.get_operator_performance())
    assert [item["net_moves_h_mean"] for item in operators] == [50, None]
    frame = frame.iloc[1:]
    result = asyncio.run(api.get_kpi_summary(45))
    assert result["avg_net_moves_h"] is None and result["kpi_achievement_rate"] is None


def test_dashboard_shows_checks_by_file_and_keeps_null():
    import config

    vessels = pd.DataFrame([
        {"Filename": f, "Vessel Name": "Ship", "Voyage": "1", "ATB": "2026-01-01",
         config.FORMULA_VERSION_COL: version}
        for f, version in [("a", None), ("b", config.FORMULA_VERSION)]
    ])
    qc = pd.DataFrame([{"Filename": "a", "QC Check": "Check"}] * 2)
    result = dash._build_vessels(vessels, qc)
    assert [(v["oldFormula"], v["qcCheck"]) for v in result] == [(True, "Check"), (False, "")]
    assert result[0]["net"] is None and result[0]["nmph"] is None
    assert [row["qcMissing"] for row in result] == [False, True]


def test_dashboard_stop_block_overrides_reason_code():
    rows = pd.DataFrame([
        {"Filename": "x", "Error Code": "m", "Stop Category": "Stop - 1",
         "Error Type": "Non-Terminal Convenience"},
        {"Filename": "x", "Stop Category": "Stop - 3"},
    ])
    delays = dash._build_delays(rows)
    assert [r["type"] for r in delays] == ["Terminal Convenience", "Other/Force Majeure"]
    assert delays[1]["code"] == ""


@pytest.mark.skipif(not shutil.which("node"), reason="Node required")
def test_dashboard_net_card_and_review_banner():
    script = (Path(__file__).resolve().parents[1] / "assets/dashboard.js").read_text(encoding="utf-8")
    compute = script[script.index("  const kpi = useMemo"):script.index("  const activeFiltersCount")]
    banner = script[script.index("function ReportChecks("):script.index("function MobilePages(")]
    js = """
    const vessels = [{net: 2, nmph: 50}, {net: null, nmph: null, oldFormula: true, qcCheck: "Check"}];
    const useMemo = fn => fn(), delays = [], kt = 45, sp = {}, reportDate = "";
    const React = {createElement: (...args) => args};
    """ + compute + banner + """
    console.log(JSON.stringify([kpi, ReportChecks({vessels})]));
    """
    result = json.loads(subprocess.check_output(["node", "-"], input=js, encoding="utf-8"))
    kpi, warning = result
    assert kpi["avgNet"] == 2 and kpi["avgNmph"] == 50
    assert kpi["above"] == kpi["eligibleCount"] == 1
    assert "1 chuyến tính theo cách cũ" in str(warning)
    assert "1 chuyến chưa tính vào năng suất QC" in str(warning)


def test_market_from_saved_wide_report_counts_movements_only():
    rows = pd.DataFrame([
        {"Vessel Name": "Demo", "Voyage": "01", "OperationType": operation,
         "Total Conts": full + empty, "Full_20": full, "Empty_40": empty}
        for operation, full, empty in [
            ("Discharge", 11000, 1000), ("Load", 20000, 4000),
            ("Shifting Dis", 20, 3), ("Shifting Load", 29, 1),
            ("  GRAND   TOTAL ", 31049, 5004), ("Total Dis", 11000, 1000),
            ("Total Load", 20000, 4000),
        ]
    ])
    before = rows.copy()
    for _ in range(2):
        result = dash._build_market_stats(pd.DataFrame(), rows)
        assert [r["OperationType"] for r in result] == rows["OperationType"][:4].tolist()
        assert [sum(r[k] for r in result) for k in ("Total Conts", "Full", "Empty", "s20", "s40")] == [
            36053, 31049, 5004, 31049, 5004
        ]
    pd.testing.assert_frame_equal(before, rows)
    assert dash._build_market_stats(pd.DataFrame(), rows.iloc[4:]) == []

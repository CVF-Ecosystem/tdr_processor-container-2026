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

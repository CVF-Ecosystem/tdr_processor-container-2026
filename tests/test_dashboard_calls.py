"""G3 data contract, using real publication and the existing Flask server."""
from datetime import datetime, timedelta
import json

import pandas as pd
import pytest
from openpyxl import Workbook

import dashboard_api as api
from tests.test_corrections import data
from tests.test_report_versions import revision
from utils.corrections import list_issues, save_changes
from utils.dashboard_calls import build_calls
from utils.dashboard_detail import ship_stops
from utils.output_store import DATABASE


@pytest.fixture
def configure(monkeypatch):
    monkeypatch.setenv("TDR_AUTH_DISABLED", "false")
    monkeypatch.setenv("TDR_API_TOKEN", "sample-only")
    monkeypatch.setattr(api, "_API_CACHE", {})
    monkeypatch.setattr(api, "IP_LIMITS", {})

    def start(root):
        monkeypatch.setattr(api, "DB_PATH", root / DATABASE)
        monkeypatch.setattr(api, "CSV_DIR", root / "data_csv")
        client = api.app.test_client()

        def read():
            response = client.get("/api/data", headers={"X-API-Token": "sample-only"})
            assert response.status_code == 200
            return json.loads(response.data, parse_constant=lambda x: pytest.fail(x))

        return client, read

    return start


def test_new_route_and_original_dashboard(tmp_path, configure):
    client, read = configure(tmp_path)
    assert client.get("/moi").status_code in (301, 302, 308)
    assert b"connection.js" in client.get("/moi/").data
    root = client.get("/")
    assert (root.status_code, root.headers["Location"]) == (302, "/moi/")
    saved = client.get("/?tab=operators&vessel=DEMO%20A%26B")
    assert saved.headers["Location"] == "/moi/?tab=operators&vessel=DEMO%20A%26B"
    old = client.get("/cu")
    assert old.status_code == 200 and b"connection.js" not in old.data
    assert client.get("/moi/connection.js").status_code == 200
    assert client.get("/moi/../config.py").status_code == 404
    assert client.get("/api/data").status_code == 401
    payload = read()
    assert payload["calls"] == payload["vessels"] == payload["held"] == []
    assert payload["lastBatch"] is None


def test_batch_and_correction_survive_cache(tmp_path, monkeypatch, configure):
    path, root, processor = data(tmp_path, monkeypatch)
    assert processor.process_tdr_files([path])["processed_count"] == 1
    _, read = configure(root)
    payload = read()
    call, = payload["calls"]
    assert call["reportId"] == payload["vessels"][0]["reportId"]
    assert payload["lastBatch"]["reports"] == [call["reportId"]]
    assert call["net"] is None and call["nmph"] is None
    assert call["breaks"][0]["hours"] is None
    assert {"missing_qc", "break"} <= {f["kind"] for f in call["flags"]}
    assert str(tmp_path) not in str(payload)
    assert read()["calls"] == payload["calls"]
    save_changes(root, list_issues(root)[0]["id"], {"J12": "01/01/2026 11:00"})
    updated = read()
    assert updated["calls"][0]["net"] == 6
    assert updated["calls"][0]["breaks"][0]["hours"] == 1
    assert not updated["lastBatch"]["reports"]  # replacement is not a new import
    assert processor.process_tdr_files([path])["processed_count"] == 0
    duplicate = read()
    assert duplicate["lastBatch"]["processed"] == 0 and duplicate["lastBatch"]["skipped"] == 1
    assert not duplicate["held"]
    later = revision(path.with_name("later.xlsx"), 9, voyage="01S")
    processor.process_tdr_files([later])
    held = read()
    assert len(held["calls"]) == 1
    assert held["lastBatch"]["held"] == held["held"]
    assert held["held"][0]["file"] == "later.xlsx" and "đối chiếu" in held["held"][0]["reason"]
    assert str(tmp_path) not in str(held)


def test_held_without_database(tmp_path, monkeypatch, configure):
    path, root, processor = data(tmp_path, monkeypatch, missing=True)
    _, read = configure(root)
    assert not read()["held"]
    processor.process_tdr_files([path])
    payload = read()
    assert not payload["calls"] and len(payload["held"]) == 1
    assert "ATD" in payload["held"][0]["reason"]
    assert payload["held"] == payload["lastBatch"]["held"]
    assert str(tmp_path) not in str(payload)


def test_two_sources_share_voyage_and_cargo_stays_separate(tmp_path):
    ships = pd.DataFrame([
        {"Filename": f, "Vessel Name": "A", "Voyage": "01", "ATB": "2026-01-01 10:00",
         "ATD": "2026-01-02 07:00", "Grand Total Conts": 10, "Gross Working (hrs)": 5}
        for f in ("a.xlsx", "b.xlsx")
    ])
    cargo = pd.DataFrame([
        {"Filename": "a.xlsx", "OperationType": op, "Full DC_20": n, 'Full RF_40"': 1, "Empty RF_45": m}
        for op, n, m in [("Discharge", 5, 1), ("Loading", 3, 0), ("Shifting Dis", 1, 0),
                        ("Shifting Load", 0, 1), ("Grand Total", 9, 2)]
    ])
    warnings = [{"filename": "b.xlsx", "reason": "Kiểm tra B"}, {"filename": "z", "reason": "Chưa ghép"}]
    result = build_calls(tmp_path / DATABASE, ships, pd.DataFrame(), pd.DataFrame(), cargo,
                         warnings, [], api._report_id)
    a, b = result["calls"]
    assert a["id"] != b["id"]
    assert a["cargo"]["dis"] == {"full": [5, 1, 0], "empty": [0, 0, 1]}
    assert a["cargo"]["shift"] == {"full": [1, 2, 0], "empty": [0, 0, 1]}
    assert a["conts"] == 10 and b["cargo"] is None and b["breaks"] is None
    assert b["flags"][-1]["detail"] == "Kiểm tra B"
    assert result["held"][0]["reason"] == "Chưa ghép"


def test_ship_stops_overlap_without_double_counting():
    book = Workbook()
    ws = book.active
    ws["B2"] = "Stop 2 (m) Waiting"
    t, h = datetime(2026, 1, 1, 8), timedelta(hours=1)
    rows = [("dis", t-h, t+h, ""), ("load", t-h, t+h, "(m)"),
            ("load", t, t+2*h, "Mưa"), ("dis", t+2*h, t+3*h, "")]
    delays = [{"From Time": t+2*h, "To Time": t+3*h, "Stop Category": "Stop - 1"}]
    stops = ship_stops(ws, (t, t+5*h, rows), delays)
    assert [s["hours"] for s in stops] == [1, 1, 1]
    assert [s["group"] for s in stops] == [2, 3, 1]
    assert [s["basis"] for s in stops] == ["code", "text", "crane"]
    assert stops[0]["outside"] == 1 and stops[0]["side"] == "both"
    book.close()


def test_restore_matches_web_revision_and_does_not_claim_a_new_import(tmp_path, monkeypatch, configure):
    from tests.test_report_versions import versions

    path, root, processor = data(tmp_path, monkeypatch)
    early = revision(path, 8, depart=15)
    late = revision(path.with_name("later.xlsx"), 11, depart=17)
    assert processor.process_tdr_files([early, late], max_workers=2)["processed_count"] == 1
    _, read = configure(root)
    latest = read()
    call, = latest["calls"]
    assert latest["lastBatch"]["reports"] == [call["reportId"]]
    assert call["stay"] == 9
    old, new = versions(root)
    processor.restore_report(old[1])
    restored = read()
    previous, = restored["calls"]
    assert not restored["lastBatch"]["reports"] and previous["source"] == early.name
    assert previous["stay"] == 7 and previous["qcIssue"] == "empty"
    assert all(f["text"] != "Thiếu chi tiết" for f in previous["flags"])
    processor.restore_report(new[1])
    assert read()["calls"] == latest["calls"]


def test_invalid_dates_are_held_not_counted(tmp_path, monkeypatch, configure):
    _, read = configure(tmp_path)
    rows = pd.DataFrame([
        {"Filename": "bad.xlsx", "Vessel Name": "A", "Voyage": "01",
         "ATB": "2026-01-01 07:00:00", "ATD": "2056-01-01 08:00:00"},
        {"Filename": "none.xlsx", "Vessel Name": "B", "Voyage": "02",
         "ATB": None, "ATD": "2026-01-01 08:00:00"},
    ])
    monkeypatch.setattr(api, "_load_table", lambda table: rows if table == "vessel_summary" else pd.DataFrame())
    result = read()
    assert not result["calls"] and len(result["held"]) == 2
    assert "ATD" in result["held"][0]["reason"] and "2056" in result["held"][0]["reason"]
    assert "ATB" in result["held"][1]["reason"]

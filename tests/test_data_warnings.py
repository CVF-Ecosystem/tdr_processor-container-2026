import asyncio

import pandas as pd
import pytest
from fastapi import BackgroundTasks
from fastapi import HTTPException

import api
import dashboard_api
from tests.test_batch_accounting import workbook
from utils.report_versions import NO_QC, REVIEW, issue_note


def test_dashboard_warnings_refresh_on_cached_response(tmp_path, monkeypatch):
    monkeypatch.setenv("TDR_AUTH_DISABLED", "true")
    monkeypatch.setattr(dashboard_api, "DB_PATH", tmp_path / "tdr_master.db")
    monkeypatch.setattr(dashboard_api, "CSV_DIR", tmp_path / "data_csv")
    monkeypatch.setattr(dashboard_api, "_API_CACHE", {"data": None, "version": None, "timestamp": 0})
    warnings = [{"filename": "missing.xlsx", "reason": issue_note("missing_source"), "report_id": "id"}]
    monkeypatch.setattr(dashboard_api, "history_warnings", lambda root: list(warnings))
    client = dashboard_api.app.test_client()
    first = client.get("/api/data").get_json()
    assert first["dataWarnings"] == warnings
    assert first["meta"]["totalsProvisional"] is True
    warnings[:] = [
        {"filename": "a.xlsx", "reason": NO_QC, "report_id": "a"},
        {"filename": "b.xlsx", "reason": issue_note("source_has_no_qc"), "report_id": "b"},
    ]
    qc_only = client.get("/api/data").get_json()
    assert qc_only["dataWarnings"] == warnings
    assert qc_only["meta"]["totalsProvisional"] is False

    # The same file can lack QC and also have an unresolved voyage revision.
    warnings[1] = dict(warnings[1], reason=f"{NO_QC} {REVIEW}")
    mixed = client.get("/api/data").get_json()
    assert mixed["dataWarnings"] == warnings
    assert mixed["meta"]["totalsProvisional"] is True

    warnings.clear()
    second = client.get("/api/data").get_json()
    assert second["dataWarnings"] == []
    assert second["meta"]["totalsProvisional"] is False

    def fail(root):
        raise OSError("history unavailable")

    monkeypatch.setattr(dashboard_api, "history_warnings", fail)
    assert client.get("/api/data").status_code == 503


def test_api_vessels_and_totals_expose_warnings(monkeypatch):
    warnings = [{"filename": "old.xlsx", "reason": "unresolved version", "report_id": "id"}]
    monkeypatch.setattr(api, "history_warnings", lambda root: warnings)
    df = pd.DataFrame([{"Filename": "old.xlsx", "Grand Total Conts": 10, "Net Working (hrs)": 2}])
    monkeypatch.setattr(api, "_get_db", lambda: None)
    monkeypatch.setattr(api, "_load_csv_data", lambda name: df.copy())
    monkeypatch.setattr(api, "_load_table_df", lambda *args: df.copy())
    vessels = asyncio.run(api.get_vessels(None, None, None, None, 100))
    kpi = asyncio.run(api.get_kpi_summary(45.0))
    for result in (vessels, kpi):
        assert result["data_warnings"] == warnings
        assert result["totals_provisional"] is True
    monkeypatch.setattr(api, "_load_csv_data", lambda name: None)
    monkeypatch.setattr(api, "_load_table_df", lambda *args: pd.DataFrame())
    for result in (
        asyncio.run(api.get_vessels(None, None, None, None, 100)),
        asyncio.run(api.get_kpi_summary(45.0)),
    ):
        assert result["data_warnings"] == warnings
        assert result["totals_provisional"] is True


def test_api_warning_lookup_failure_is_unavailable(monkeypatch):
    def fail(root):
        raise OSError("history unavailable")

    monkeypatch.setattr(api, "history_warnings", fail)
    monkeypatch.setattr(api, "_get_db", lambda: None)
    monkeypatch.setattr(api, "_load_csv_data", lambda name: None)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.get_vessels(None, None, None, None, 100))
    assert exc.value.status_code == 503


def test_api_same_source_reprocessing_is_not_duplicate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "input"
    folder.mkdir()
    workbook(folder / "a.xlsx")
    request = api.ProcessingRequest(input_dir=str(folder), output_dir=str(tmp_path / "outputs"))
    first = asyncio.run(api.trigger_processing(request, BackgroundTasks()))
    again = asyncio.run(api.trigger_processing(request, BackgroundTasks()))
    assert first.processed_count == 1
    assert again.duplicate_count == 0
    request.overwrite = True
    reprocessed = asyncio.run(api.trigger_processing(request, BackgroundTasks()))
    assert reprocessed.processed_count == 1
    assert reprocessed.duplicate_count == 0

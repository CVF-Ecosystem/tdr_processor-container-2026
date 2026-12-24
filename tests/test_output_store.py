"""Integrity checks across desktop, Watch, parallel processing and interrupted writes."""

import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from core_processor import process_tdr_files_parallel
from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.output_store import (
    DATABASE, PENDING, SUMMARY, TARGETS, check_history, digest, output_lock,
)


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = [tmp_path / f"source_{i}.xlsx" for i in range(5)]
    for path in paths:
        workbook(path, voyage=path.stem)
    return ReportProcessor(output_dir=tmp_path / "out"), paths


def snapshot(root):
    return {path: digest(root / path) for path in TARGETS if (root / path).exists()}


@pytest.mark.parametrize("damage", ["only_db", "missing_csv", "bad_book", "missing_rows", "alias", "orphan"])
def test_incomplete_history_is_preserved_even_on_overwrite(batch, damage):
    proc, files = batch
    root = proc.output_dir
    assert proc.process_tdr_files(files[:2])["processed_count"] == 2
    if damage == "only_db":
        for path in snapshot(root):
            if path != DATABASE:
                (root / path).unlink()
    elif damage == "missing_csv":
        (root / "data_csv/vessel_summary.csv").unlink()
    elif damage == "bad_book":
        (root / SUMMARY).write_bytes(b"broken")
    else:
        with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
            if damage == "missing_rows":
                conn.execute("DELETE FROM vessel_summary")
            elif damage == "alias":
                conn.execute("CREATE TABLE delay_events AS SELECT 'lost.xlsx' AS Filename")
            else:
                conn.execute("INSERT INTO _tdr_sources VALUES ('lost.xlsx', 'missing')")
    before = snapshot(root)
    for overwrite in (False, True):
        result = proc.process_tdr_files(files[2:], overwrite=overwrite)
        assert result["export_failed"] and not result["processed_count"]
        assert snapshot(root) == before


@pytest.mark.parametrize("interrupt", [False, True])
@pytest.mark.parametrize("first_write", [False, True])
def test_recover_and_retry_without_overwrite(batch, monkeypatch, interrupt, first_write):
    proc, files = batch
    root = proc.output_dir
    if not first_write:
        assert proc.process_tdr_files(files[:1])["processed_count"] == 1
    before = snapshot(root)
    replace = Path.replace

    def stop_last_write(src, dest):
        if dest == root / SUMMARY and "new" in src.parts:
            assert snapshot(root) != before
            raise KeyboardInterrupt() if interrupt else OSError("busy")
        return replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", stop_last_write)
        if interrupt:
            with pytest.raises(KeyboardInterrupt):
                proc.process_tdr_files(files[1:2])
            assert (root / PENDING).exists()
        else:
            failed = proc.process_tdr_files(files[1:2])
            assert failed["export_failed"] and not failed["processed_count"]
            assert snapshot(root) == before
    assert ReportProcessor(output_dir=root).process_tdr_files(files[1:2])["processed_count"] == 1
    assert not (root / PENDING).exists()
    assert check_history(root)[0] == {p.name for p in files[int(first_write):2]}


def test_conflict_does_not_change_existing_reports(batch):
    proc, files = batch
    root = proc.output_dir
    assert proc.process_tdr_files(files[:1])["processed_count"] == 1
    before = snapshot(root)
    with output_lock(root):
        assert ReportProcessor(output_dir=root).process_tdr_files(files)["export_failed"]
    assert snapshot(root) == before
    files[0].write_bytes(b"changed")
    result = proc.process_tdr_files(files[:1])
    assert "thay đổi" in result["skipped_details"][0]["reason"]
    assert snapshot(root) == before
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        conn.execute("DROP TABLE _tdr_sources")
    unsigned = snapshot(root)
    legacy = proc.process_tdr_files(files[:1])
    assert legacy["skipped_details"][0]["reason"].startswith("Nội dung đã thay đổi. ")
    assert snapshot(root) == unsigned


def test_parallel_batch_one_publication(batch, monkeypatch):
    proc, files = batch
    export = ReportProcessor._save_sqlite
    calls = []

    def count(self, data):
        calls.append(1)
        export(self, data)

    monkeypatch.setattr(ReportProcessor, "_save_sqlite", count)
    result = process_tdr_files_parallel(files, proc.output_dir, max_workers=3)
    assert result["processed_count"] == 5 and len(calls) == 1
    assert check_history(proc.output_dir)[0] == {p.name for p in files}
    again = process_tdr_files_parallel(files, proc.output_dir, max_workers=2)
    assert again["skipped_count"] == 5 and len(calls) == 1


def test_replacement_with_no_qc_and_late_parser_failure(batch, monkeypatch):
    proc, files = batch
    root = proc.output_dir

    def extract(path):
        row = {"Filename": path.name, "Vessel Name": "DEMO", "Voyage": f"{files.index(path)+1:03d}"}
        proc.all_vessel_dfs.append(pd.DataFrame([row]))
        if path == files[0] and not (root / DATABASE).exists():
            proc.all_qc_dfs.append(pd.DataFrame([{**row, "QC No.": "GC01"}]))
        return path != files[2]

    monkeypatch.setattr(proc, "_process_single_file", extract)
    assert proc.process_tdr_files(files[:3])["processed_count"] == 2
    assert check_history(root)[0] == {p.name for p in files[:2]}
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute("SELECT count(*) FROM qc_productivity").fetchone() == (1,)
    # Reparse the same bytes with the corrected parser (no QC).
    assert proc.process_tdr_files(files[:1], overwrite=True)["processed_count"] == 1
    assert check_history(root)[0] == {p.name for p in files[:2]}
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute("SELECT count(*) FROM qc_productivity").fetchone() == (0,)
        assert set(conn.execute("SELECT DISTINCT Voyage FROM vessel_summary")) == {("001",), ("002",)}


def test_desktop_write_open_and_dashboard_share_root(batch, tmp_path, monkeypatch):
    import main

    _, files = batch
    base = tmp_path / "desktop"
    app = Mock(output_dir=base, _dashboard=None, _dashboard_poll=None)
    app.after.side_effect = lambda delay, func, *args: func(*args)
    dialogs = Mock()
    launch = Mock()
    start = Mock()
    monkeypatch.setattr(main, "messagebox", dialogs)
    monkeypatch.setattr(main.subprocess, "Popen", launch)
    monkeypatch.setattr(main.os, "startfile", start, raising=False)
    monkeypatch.setenv("TDR_DB_PATH", str(tmp_path / "obsolete.db"))
    main.App.processing_worker(app, files[:1], base, False)
    assert app.on_processing_complete.call_args.args[0]["processed_count"] == 1
    assert check_history(base / "outputs")[0] == {files[0].name}
    assert not (tmp_path / "outputs" / DATABASE).exists()
    main.App.open_output_folder(app)
    start.assert_called_once_with(base / "outputs")
    main.App.open_web_dashboard(app)
    env = launch.call_args.kwargs["env"]
    assert env["TDR_WORKDIR"] == str(base)
    assert env["TDR_DB_PATH"] == str(base / "outputs" / DATABASE)
    monkeypatch.setattr(main.sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / "tdr_dashboard.pbix").write_bytes(b"template")
    main.App.open_powerbi_report(app)
    assert next((base / "outputs").glob("*.pbix")).read_bytes() == b"template"
    dialogs.showerror.assert_not_called()


def test_dashboard_refreshes_immediately_and_rejects_partial_reads(batch, monkeypatch):
    import dashboard_api as web

    proc, files = batch
    root = proc.output_dir
    monkeypatch.setenv("TDR_AUTH_DISABLED", "true")
    monkeypatch.setattr(web, "DB_PATH", root / DATABASE)
    monkeypatch.setattr(web, "CSV_DIR", root / "data_csv")
    monkeypatch.setattr(web, "_API_CACHE", {"timestamp": 0, "data": None})
    client = web.app.test_client()
    assert proc.process_tdr_files(files[:1])["processed_count"] == 1
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    before = snapshot(root)
    assert client.get("/api/data").get_json()["meta"]["vesselCount"] == 1
    assert snapshot(root) == before
    assert not list(root.glob("tdr_master.db-*"))
    assert proc.process_tdr_files(files[1:2])["processed_count"] == 1
    assert client.get("/api/data").get_json()["meta"]["vesselCount"] == 2
    assert client.get("/api/meta").get_json()["vesselCount"] == 2
    (root / PENDING).mkdir()
    assert client.get("/api/data").status_code == 503
    assert client.get("/api/meta").status_code == 503


def test_mixed_report_dates_and_missing_values_can_be_saved(batch):
    from datetime import time

    proc, _ = batch
    data = pd.DataFrame({"times": pd.Series([time(9, 30), pd.NaT, None], dtype=object)})
    assert proc._prepare_df_for_sqlite(data)["times"].tolist() == ["09:30:00", None, None]


def test_legacy_text_metrics_are_numeric_when_aggregated():
    from dashboard_api import _build_feed, _build_qc_data, _build_operators

    vessels = pd.DataFrame({"Operator": ["A", "A"], "Vessel Moves/Net Hour": ["2", "6"]})
    qc = pd.DataFrame({
        "Vessel Name": ["SAMPLE", "SAMPLE"], "QC No.": ["QC1", "QC1"],
        "Total Conts": ["12", "3"], "Net moves/h": ["1", "5"],
    })
    delay = pd.DataFrame({"Duration (hrs)": ["0.25", "0.75"]})
    messages = [entry["m"] for entry in _build_feed(vessels, delay, qc)]
    assert any("avg nmh 3.0" in text for text in messages)
    assert any("1.00h total" in text for text in messages)
    assert _build_operators(vessels)[0]["nmh"] == 4
    assert _build_qc_data(qc, "Delay")[0]["tot"] == 15

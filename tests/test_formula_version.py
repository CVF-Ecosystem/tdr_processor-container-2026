"""Formula upgrades must not turn a replay into a duplicate or a new voyage."""
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import openpyxl
import pandas as pd
import pytest

import config
from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.output_store import DATABASE, SUMMARY, check_history, digest
from utils.report_versions import outdated_count


def _identity(root):
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        return dict(conn.execute("SELECT alias,report_id FROM _tdr_versions WHERE active=1"))


@pytest.mark.parametrize("renamed", [False, True])
def test_replay_recomputes_old_formula_only_once(tmp_path, monkeypatch, renamed):
    monkeypatch.chdir(tmp_path)
    p = ReportProcessor(output_dir=tmp_path / "reports")
    root = p.output_dir
    first, second = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    workbook(first, voyage="01S")
    workbook(second, voyage="02S")
    with monkeypatch.context() as old:
        old.setattr(config, "FORMULA_VERSION", "old")
        assert p.process_tdr_files([first])["processed_count"] == 1
    assert outdated_count(root) == 1
    added = p.process_tdr_files([second])
    assert added["outdated_count"] == 1 and "1 chuyến tính theo cách cũ" in added["message"]
    before = _identity(root)
    source = first
    if renamed:
        source = tmp_path / "copy.xlsx"
        source.write_bytes(first.read_bytes())
    refreshed = p.process_tdr_files([source], max_workers=2)
    assert refreshed["processed_count"] == 1 and refreshed["outdated_count"] == 0
    assert _identity(root) == before and outdated_count(root) == 0
    assert check_history(root)[1] == {x.name: digest(x) for x in (first, second)}
    for frame in (pd.read_csv(p.data_csv_dir / "vessel_summary.csv"), pd.read_excel(root / SUMMARY)):
        assert len(frame) == 2
        assert set(frame[config.FORMULA_VERSION_COL]) == {config.FORMULA_VERSION}
    assert not p.process_tdr_files([source])["processed_count"]


@pytest.mark.parametrize("workers", [1, 2])
def test_replay_upgrades_formula_with_original_app_edits(tmp_path, monkeypatch, workers):
    from tests.test_corrections import data
    from utils.corrections import list_issues, save_changes

    path, root, p = data(tmp_path, monkeypatch)
    with monkeypatch.context() as old:
        old.setattr(config, "FORMULA_VERSION", "old-with-edits")
        p.process_tdr_files([path])
        save_changes(root, list_issues(root)[0]["id"], {"E3": "02S", "J12": "01/01/2026 11:00"})
    identity = _identity(root)
    rename = path.with_name("renamed.xlsx")
    rename.write_bytes(path.read_bytes())
    result = p.process_tdr_files([rename, path], max_workers=workers)
    assert result["processed_count"] == 1 and result["outdated_count"] == 0
    assert result["reports"][0]["voyage"] == "02S"
    assert _identity(root) == identity
    frame = pd.read_excel(root / SUMMARY)
    assert frame["Net Working (hrs)"].tolist() == [6]
    assert frame["Voyage"].tolist() == ["02S"]
    assert not p.process_tdr_files([rename, path], overwrite=True)["processed_count"]
    with closing(sqlite3.connect(root / DATABASE)) as db:
        assert db.execute("SELECT COUNT(*) FROM _tdr_edits").fetchone()[0] == 1


def test_unversioned_store_recalculates_same_bytes_without_overwrite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = ReportProcessor(output_dir=tmp_path / "reports")
    source = tmp_path / "qc.xlsx"
    workbook(source)
    start = datetime(2026, 1, 1, 8)
    with closing(openpyxl.load_workbook(source)) as book:
        ws = book.active
        ws["E6"] = start + timedelta(hours=12)
        ws["B41"] = "CRANES PRODUCTIVITY"
        for column, label in zip("BCDEFK", ("QC No.", "Start", "End", "Gross working", "Delay times", "Total (Conts)")):
            ws[column+"42"] = label
        for col, value in zip("BCDEFK", ("GW01", start, start+timedelta(hours=10), timedelta(hours=10), timedelta(hours=1), 200)):
            ws[col+"44"] = value
        ws["B52"], ws["B53"], ws["C53"] = "* Delay times record:", "QC No.", "GW01"
        for n in [1, 2, 3]:
            r = 49 + 6*n
            ws[f"B{r}"] = f"Stop - {n}"
            ws[f"C{r}"], ws[f"D{r}"], ws[f"E{r}"] = "From", "To", "Hours"
            ws[f"C{r+1}"], ws[f"D{r+1}"] = start + timedelta(hours=n), start + timedelta(hours=n+1)
            ws[f"E{r+1}"] = timedelta(hours=1)
            ws[f"B{r+5}"] = "Total stop"
        book.save(source)
    with monkeypatch.context() as old:
        old.setattr(config, "VESSEL_COLS_OUTPUT_ORDER",
                    [k for k in config.VESSEL_COLS_OUTPUT_ORDER if k != config.FORMULA_VERSION_COL])
        assert p.process_tdr_files([source], confirm_review=lambda *_: True)["processed_count"] == 1
    assert outdated_count(p.output_dir) == 1
    rejected = p.process_tdr_files([source])
    assert rejected["outdated_count"] == 1 and not rejected["processed_count"]
    refreshed = p.process_tdr_files([source], confirm_review=lambda *_: True)
    assert refreshed["processed_count"] == 1 and refreshed["outdated_count"] == 0
    for name, speed in (("qc_productivity", 25.0), ("qc_operator_productivity", 28.6)):
        frame = pd.read_csv(p.data_csv_dir / (name+".csv"))
        assert frame["Net moves/h"].tolist() == [speed]


def test_notice_shows_count_then_disappears():
    from main import App
    app = SimpleNamespace(formula_label=Mock())
    App._show_formula_notice(app, 3)
    assert "3 chuyến" in app.formula_label.config.call_args.kwargs["text"]
    app.formula_label.grid.assert_called_once()
    App._show_formula_notice(app, 0)
    app.formula_label.grid_remove.assert_called_once()


def test_recurring_qc_hours_match_all_replicas(tmp_path, monkeypatch):
    from utils.history_repair import audit_history

    monkeypatch.chdir(tmp_path)
    processor = ReportProcessor(output_dir=tmp_path / "reports")
    source = tmp_path / "fractions.xlsx"
    workbook(source)
    start = datetime(2026, 1, 1, 8)
    # This duration reproduces Excel's last-digit rounding of fractional hours.
    duration = timedelta(hours=11, minutes=20, seconds=8)
    with closing(openpyxl.load_workbook(source)) as book:
        ws = book.active
        ws["E6"] = start + timedelta(hours=12)
        ws["B41"] = "CRANES PRODUCTIVITY"
        for col, label, value in zip(
            "BCDEFK",
            ("QC No.", "Start", "End", "Gross working", "Delay times", "Total (Conts)"),
            ("GW01", start, start + duration, duration, timedelta(), 200),
        ):
            ws[col + "42"] = label
            ws[col + "44"] = value
        book.save(source)
    result = processor.process_tdr_files([source], confirm_review=lambda *_: True)
    assert result["processed_count"] == 1
    for name in ("qc_productivity", "qc_operator_productivity"):
        frame = pd.read_csv(processor.data_csv_dir / (name + ".csv"))
        assert round(frame.loc[0, "Net working (hrs)"] * 3600) == duration.total_seconds()
    assert audit_history(processor.output_dir)["status"] == "consistent"

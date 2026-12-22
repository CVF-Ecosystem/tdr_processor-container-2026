from datetime import datetime

import pytest
from openpyxl import Workbook

from core_processor import auto_process_input_folder
from process_folders import process_folders
from report_processor import ReportProcessor


def workbook(path, voyage="01S"):
    book = Workbook()
    sheet = book.active
    sheet.title = "TDR"
    for key, value in {
        "B2": "Vessel:", "E2": "SAMPLE", "B3": "Voyage:", "E3": voyage,
        "L4": "Date:", "O4": datetime(2026, 1, 1),
        "L5": "ATB:", "O5": datetime(2026, 1, 1, 8),
        "B6": "ATD:", "E6": datetime(2026, 1, 1, 16),
    }.items():
        sheet[key] = value
    book.save(path)
    book.close()


@pytest.mark.parametrize("dedup", [True, False])
@pytest.mark.parametrize("good", [True, False])
def test_rejections_are_accounted_for(tmp_path, dedup, good):
    src = tmp_path / "input"
    src.mkdir()
    (src / "bad.xlsx").write_bytes(b"invalid")
    if good:
        workbook(src / "sample.Xls")
    result = auto_process_input_folder(src, tmp_path / "out", check_duplicates=dedup)
    assert result["processed_count"] == int(good)
    assert result["skipped_count"] == 1
    assert result["skipped_details"][0]["filename"] == "bad.xlsx"
    assert "invalid ZIP signature" in result["errors"][0]


def test_two_folders_keep_their_own_exports(tmp_path):
    src = tmp_path / "in"
    out = tmp_path / "out"
    inputs = []
    for name in ("01", "02"):
        directory = src / name
        directory.mkdir(parents=True)
        path = directory / "same.xlsx"
        workbook(path, voyage=name)
        inputs.append(path)
    merged = ReportProcessor(output_dir=tmp_path / "merged").process_tdr_files(inputs)
    assert merged["processed_count"] == 2 and merged["skipped_count"] == 0
    import csv
    with (tmp_path / "merged/data_csv/vessel_summary.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert {r["Voyage"] for r in rows} == {"01", "02"}
    assert len({r["Filename"] for r in rows}) == 2
    batches = process_folders(src, out)
    assert set(batches) == {"01", "02"}
    for name, result in batches.items():
        assert result["processed_count"] == 1
        assert (out / name / "data_csv/vessel_summary.csv").exists()
        assert [p.name for p in (src / name).iterdir()] == ["same.xlsx"]
    with pytest.raises(FileExistsError):
        process_folders(src, out)
    with pytest.raises(ValueError):
        process_folders(src, src / "nested")


@pytest.mark.parametrize("kind", ["excel", "sqlite", "csv"])
def test_failed_export_with_bad_input(tmp_path, monkeypatch, kind):
    import report_processor
    src = tmp_path / "input" / "01"
    src.mkdir(parents=True)
    workbook(src / "good.xlsx")
    (src / "bad.xlsx").write_bytes(b"invalid")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    if kind == "excel":
        monkeypatch.setattr(report_processor, "append_df_to_excel", lambda *a, **kw: None)
    elif kind == "sqlite":
        monkeypatch.setattr(report_processor.sqlite3, "connect", fail)
    else:
        monkeypatch.setattr(ReportProcessor, "_save_csv_files", fail)
    result = process_folders(src.parent, tmp_path / "output")["01"]
    assert result["export_failed"]
    assert "Excel report" in result["message"] or "disk full" in result["message"]
    assert result["skipped_count"] == 1
    assert any("bad.xlsx" in err for err in result["errors"])


def test_incomplete_output_isolated(tmp_path, monkeypatch):
    import process_folders as cli
    import sqlite3
    original = cli.auto_process_input_folder

    def drop_rows(folder, target, **kwargs):
        report = original(folder, target, **kwargs)
        if folder.name == "01":
            db = sqlite3.connect(target / "tdr_master.db")
            db.execute("DELETE FROM vessel_summary")
            db.commit()
            db.close()
        if folder.name == "02":
            (target / "data_csv/vessel_summary.csv").unlink()
        return report

    monkeypatch.setattr(cli, "auto_process_input_folder", drop_rows)
    for name in ("01", "02", "03"):
        folder = tmp_path / "in" / name
        folder.mkdir(parents=True)
        workbook(folder / "sample.xlsx")
    results = process_folders(tmp_path / "in", tmp_path / "out")
    assert "SQLite" in results["01"]["errors"][0]
    assert results["02"]["export_failed"]
    assert not results["03"].get("export_failed")
    assert results["03"]["processed_count"] == 1


def test_cli_legacy_xls(tmp_path):
    import subprocess
    import sys
    folder = tmp_path / "in" / "01"
    folder.mkdir(parents=True)
    (folder / "legacy.xls").write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(512))
    run = subprocess.run(
        [sys.executable, "-B", "-m", "process_folders", str(folder.parent), str(tmp_path / "out")],
        capture_output=True, text=True,
    )
    assert run.returncode == 1
    assert "Legacy XLS" in run.stderr

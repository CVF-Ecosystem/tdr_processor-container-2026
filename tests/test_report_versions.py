"""Stable selection even after rename, re-copy, parser fix or restore."""

from contextlib import closing
from datetime import datetime
import os
import re
import shutil
import sqlite3
from zipfile import ZipFile

import openpyxl
import pandas as pd
import pytest

from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.corrections import correction_history, list_issues, save_changes, undo_correction
from utils.history_repair import audit_history
from utils.output_store import DATABASE, TARGETS, check_history, digest
from utils.report_versions import saved_at, history_warnings


def revision(path, hour, *, voyage="001", atb=8, depart=16):
    path.parent.mkdir(exist_ok=True)
    workbook(path, voyage=voyage)
    with closing(openpyxl.load_workbook(path)) as wb:
        wb.active["O5"] = atb if isinstance(atb, datetime) else datetime(2026, 1, 1, atb)
        wb.active["E6"] = datetime(2026, 1, 1, depart)
        wb.save(path)
    with ZipFile(path) as src:
        parts = {k: src.read(k) for k in src.namelist()}
    stamp = f"2026-03-03T{hour or 0:02}:00:00Z".encode()
    parts["docProps/core.xml"] = re.sub(
        rb"(<dcterms:modified[^>]*>).*?(</dcterms:modified>)",
        (lambda m: m[1] + stamp + m[2]) if hour else b"",
        parts["docProps/core.xml"],
    )
    with ZipFile(path, "w") as dest:
        for key, value in parts.items():
            dest.writestr(key, value)
    os.utime(path, (1800000000 - (hour or 0),) * 2)
    return path


@pytest.fixture
def processor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return ReportProcessor(output_dir=tmp_path / "out")


def versions(root):
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        return conn.execute(
            "SELECT source_name,report_id,modified,active FROM _tdr_versions ORDER BY modified"
        ).fetchall()


@pytest.mark.parametrize("mode", ["separate", "forward", "reverse", "same-name"])
def test_newest_by_excel_time_restore_and_no_watch_rollback(processor, tmp_path, mode):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "in" / "a.xlsx", 1)
    b = revision(tmp_path / "other" / ("a.xlsx" if mode == "same-name" else "b.xlsx"), 22, depart=15)
    assert a.stat().st_mtime > b.stat().st_mtime and saved_at(a) < saved_at(b)
    if mode in {"separate", "same-name"}:
        assert p.process_tdr_files([a])["processed_count"] == 1
        result = p.process_tdr_files([b])
        assert "Đã thay" in result["message"]
    else:
        result = p.process_tdr_files([a, b] if mode == "forward" else [b, a], max_workers=2)
    assert result["processed_count"] == 1
    assert check_history(root)[1] == {b.name: digest(b)}
    old, new = versions(root)
    assert old[3] == 0 and new[3] == 1 and old[1] != new[1]
    assert not p.process_tdr_files([a], overwrite=True)["processed_count"]
    assert not p.process_tdr_files([a])["processed_count"]
    assert p.restore_report(old[1])
    assert check_history(root)[1] == {a.name: digest(a)}
    assert not p.process_tdr_files([b])["processed_count"]
    assert p.restore_report(new[1])
    assert check_history(root)[1] == {b.name: digest(b)}
    assert not audit_history(root)["blocking"]


@pytest.mark.parametrize("hour,atb", [(None, 8), (1, 8), (2, 9)])
def test_uncertain_pair_preserves_current_output(processor, tmp_path, hour, atb):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    b = revision(tmp_path / "b.xlsx", hour, atb=atb, depart=15)
    assert p.process_tdr_files([a])["processed_count"] == 1
    before = {f: digest(root / f) for f in TARGETS if (root / f).exists()}
    result = p.process_tdr_files([b], overwrite=True)
    reason = result["skipped_details"][0]["reason"]
    assert "đối chiếu" in reason and a.name in reason and b.name in reason
    assert all(digest(root / f) == value for f, value in before.items())


def test_reparse_own_source_only_and_update_all_details(processor, tmp_path, monkeypatch):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    copied = tmp_path / "copy.xlsx"
    shutil.copyfile(a, copied)
    original = ReportProcessor._process_single_file
    count = [2]

    def read(worker, path):
        assert original(worker, path)
        worker.all_vessel_dfs[0]["Grand Total Conts"] = count[0]
        worker.all_qc_dfs.append(
            pd.DataFrame([{"Filename": path.name, "QC No.": "01", "Total Conts": count[0]}])
        )
        return True

    monkeypatch.setattr(ReportProcessor, "_process_single_file", read)
    assert p.process_tdr_files([a])["processed_count"] == 1
    count[0] = 3
    assert p.process_tdr_files([copied], overwrite=True)["processed_count"] == 0
    assert p.process_tdr_files([a], overwrite=True)["processed_count"] == 1
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute('SELECT "Total Conts" FROM qc_productivity').fetchall() == [(3,)]
    b = revision(tmp_path / "b.xlsx", 2)
    count[0] = 4
    assert p.process_tdr_files([b])["processed_count"] == 1
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute('SELECT Filename,"Total Conts" FROM qc_productivity').fetchall() == [(b.name, 4)]
    p.restore_report(versions(root)[0][1])
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute('SELECT Filename,"Total Conts" FROM qc_productivity').fetchall() == [(a.name, 3)]


def test_same_filename_different_voyage_survives_overwrite_and_continues(processor, tmp_path):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    assert p.process_tdr_files([a])["processed_count"] == 1
    revision(a, 2, voyage="01")
    held = p.process_tdr_files([a], overwrite=True)
    assert not held["processed_count"] and len(check_history(root)[0]) == 1
    (path, sha, question, options), = held["date_questions"]
    assert "001" in question and [label for label, _ in options] == ["Sửa lại 001", "Là chuyến khác"]
    assert p.process_tdr_files([a], approval=(path, sha, "add"))["processed_count"] == 1
    assert len(check_history(root)[0]) == 2
    assert len(history_warnings(root)) == 2
    assert len({r[1] for r in versions(root)}) == 2
    assert not p.process_tdr_files([a])["processed_count"]
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        rows = conn.execute('SELECT Voyage,"TDR Status" FROM vessel_summary').fetchall()
        assert {r[0] for r in rows} == {"01", "001"}
        assert all("QC" in row[1] for row in rows)


def test_voyage_corrected_in_excel_replaces_the_call_chosen_by_the_user(processor, tmp_path):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    p.process_tdr_files([a])
    revision(a, 2, voyage="01")
    (path, sha, _, options), = p.process_tdr_files([a])["date_questions"]
    pending, = [i for i in list_issues(root) if i["id"].startswith("pending:")]
    with pytest.raises(ValueError, match="Nhập lại tệp"):
        save_changes(root, pending["id"], {"E6": "01/01/2026 21:00"})
    assert not p.process_tdr_files([a], approval=(path, sha, "stale"))["processed_count"]
    result = p.process_tdr_files([a], approval=(path, sha, options[0][1]))
    assert result["processed_count"] == result["replaced_count"] == 1
    assert check_history(root) == ({a.name}, {a.name: digest(a)})
    assert not [i for i in list_issues(root) if i["id"].startswith("pending:")]
    undo_correction(root, correction_history(root)[0]["id"])
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        assert conn.execute("SELECT Voyage FROM vessel_summary").fetchall() == [("001",)]


def test_corrected_voyage_that_another_file_already_holds_is_compared(processor, tmp_path):
    p, root = processor, processor.output_dir
    a, b = revision(tmp_path / "a.xlsx", 1), revision(tmp_path / "b.xlsx", 1, voyage="02")
    assert p.process_tdr_files([a, b])["processed_count"] == 2
    revision(a, 2, voyage="02")
    result = p.process_tdr_files([a])
    assert not result["processed_count"] and not result["date_questions"]
    assert "tệp khác" in result["skipped_details"][0]["reason"]
    assert check_history(root)[0] == {"a.xlsx", "b.xlsx"}


def test_same_file_reloaded_replaces_itself_but_never_with_an_older_excel(processor, tmp_path):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 5)
    p.process_tdr_files([a])
    for hour, atb in ((5, 9), (None, 10), (6, 11)):
        assert p.process_tdr_files([revision(a, hour, atb=atb)])["replaced_count"] == 1
    current = digest(a)
    assert not p.process_tdr_files([revision(a, 2, atb=11, depart=15)])["processed_count"]
    assert check_history(root)[1] == {a.name: current}


def test_legacy_pair_requires_explicit_confirmation_and_is_reversible(processor, tmp_path):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    b = revision(tmp_path / "b.xlsx", 2, voyage="002")
    assert p.process_tdr_files([a, b])["processed_count"] == 2
    # Reproduce a consistent pre-upgrade pair, once with no time evidence.
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        conn.execute("UPDATE vessel_summary SET Voyage='001'")
        conn.execute("UPDATE _tdr_versions SET modified=NULL WHERE alias=?", (b.name,))
    csv = root / "data_csv/vessel_summary.csv"
    csv.write_bytes(csv.read_bytes().replace(b"002", b"001"))
    from utils.output_store import SUMMARY

    with closing(openpyxl.load_workbook(root / SUMMARY)) as book:
        sheet = book.active
        col = next(sheet.values).index("Voyage") + 1
        sheet.cell(3, col).value = "001"
        book.save(root / SUMMARY)
    (first,) = p.revision_choices()
    assert first["proposed"] is None
    assert not p.process_tdr_files([b])["processed_count"]
    assert len(check_history(root)[0]) == 2
    (choice,) = p.revision_choices()
    assert choice["proposed"] == b.name
    with pytest.raises(ValueError):
        p.resolve_revisions({first["group"]: a.name})
    assert len(p.resolve_revisions({choice["group"]: b.name})) == 1
    assert check_history(root)[0] == {b.name}
    assert p.restore_report(versions(root)[0][1])
    assert check_history(root)[0] == {a.name}


def test_failed_replacement_never_activates_new_report(processor, tmp_path, monkeypatch):
    p, root = processor, processor.output_dir
    a = revision(tmp_path / "a.xlsx", 1)
    b = revision(tmp_path / "b.xlsx", 2)
    assert p.process_tdr_files([a])["processed_count"] == 1
    original = {f: digest(root / f) for f in TARGETS if (root / f).exists()}
    save = ReportProcessor._save_sqlite

    def fail(*args, **kwargs):
        save(*args, **kwargs)
        raise OSError("simulated full disk")

    monkeypatch.setattr(ReportProcessor, "_save_sqlite", fail)
    assert p.process_tdr_files([b])["export_failed"]
    assert all(digest(root / f) == v for f, v in original.items())
    assert len(versions(root)) == 1


def test_older_late_arrival_is_not_activated_by_overwrite(processor, tmp_path):
    a = revision(tmp_path / "a.xlsx", 1)
    b = revision(tmp_path / "b.xlsx", 2)
    assert processor.process_tdr_files([b])["processed_count"] == 1
    assert not processor.process_tdr_files([a], overwrite=True)["processed_count"]
    assert check_history(processor.output_dir)[1] == {b.name: digest(b)}
    assert not processor.process_tdr_files([a])["processed_count"]
    assert len(versions(processor.output_dir)) == 2


def test_csv_only_history_is_provisional(tmp_path):
    folder = tmp_path / "data_csv"
    folder.mkdir()
    (folder / "vessel_summary.csv").write_text("Filename\nlegacy.xlsx\n", encoding="utf-8")
    (warning,) = history_warnings(tmp_path)
    assert warning["filename"] == "legacy.xlsx" and "CSV" in warning["reason"]


def test_restore_keeps_excel_dates_after_next_import(processor, tmp_path):
    from utils.output_store import SUMMARY

    root = processor.output_dir
    first = revision(tmp_path / "first.xlsx", 1)
    newer = revision(tmp_path / "later.xlsx", 2, depart=15)

    def dates():
        with closing(openpyxl.load_workbook(root / SUMMARY, read_only=True)) as wb:
            rows = wb.active.rows
            keys = [cell.value for cell in next(rows)]
            row = next(r for r in rows if r[keys.index("Filename")].value == first.name)
            by_name = dict(zip(keys, row))
            assert by_name["Voyage"].value == "001"
            selected = [by_name[k] for k in ("Report Date", "ATB", "ATD")]
            assert all(cell.is_date and isinstance(cell.value, datetime) for cell in selected)
            return [cell.value for cell in selected]

    def other_exports():
        with closing(sqlite3.connect(root / DATABASE)) as conn:
            stored = conn.execute("SELECT * FROM vessel_summary").fetchall()
        return stored, (root / "data_csv/vessel_summary.csv").read_bytes()

    assert processor.process_tdr_files([first])["processed_count"] == 1
    original, copies = dates(), other_exports()
    assert processor.process_tdr_files([newer])["processed_count"] == 1
    processor.restore_report(versions(root)[0][1])
    assert dates() == original
    assert other_exports() == copies
    extra = revision(tmp_path / "extra.xlsx", 3, voyage="002")
    assert processor.process_tdr_files([extra])["processed_count"] == 1
    assert dates() == original
    assert not audit_history(root)["blocking"]


def test_fractional_atb_uses_the_stored_second_not_rounding(processor, tmp_path):
    from utils.report_versions import voyage

    stamp = datetime(2026, 1, 1, 8, 0, 30, 500000)
    a = revision(tmp_path / "a.xlsx", 1, atb=stamp)
    b = revision(tmp_path / "b.xlsx", 2, atb=stamp, depart=15)
    assert processor.process_tdr_files([a])["processed_count"] == 1
    assert processor.process_tdr_files([a], overwrite=True)["processed_count"] == 1
    assert processor.process_tdr_files([b])["processed_count"] == 1
    assert check_history(processor.output_dir)[1] == {b.name: digest(b)}
    c = revision(tmp_path / "c.xlsx", 3, atb=stamp.replace(second=31))
    assert not processor.process_tdr_files([c])["processed_count"]
    assert voyage({"ATB": stamp})[-1] == "2026-01-01T08:00:30"
    assert voyage({"ATB": None})[-1] == ""


def test_decode_restores_only_known_date_and_time_columns():
    from datetime import date, time

    import config
    from utils.report_versions import Version, decode, encode

    def frame(**values):
        return pd.DataFrame([{"Filename": "sample.xlsx", **values}])

    stamp = "2026-01-01 08:00:30"
    frames = {
        config.VESSEL_MASTER_FILE: frame(**{"Report Date": "2026-01-01", "ATD": "invalid", "Notes": stamp}),
        config.QC_MASTER_FILE: frame(**{"Start Time": "08:00:30", "QC No.": "001"}),
        config.QC_OPERATOR_MASTER_FILE: frame(**{"End Time": "09:30:00"}),
        config.DELAY_MASTER_FILE: frame(**{"From Time": stamp, "To Time": None}),
    }
    restored = decode(Version("sample.xlsx", "id", "sample.xlsx", None, None, (), encode(frames)))
    vessel = restored[config.VESSEL_MASTER_FILE].iloc[0]
    assert vessel["Report Date"] == date(2026, 1, 1)
    assert vessel["ATD"] == "invalid" and vessel["Notes"] == stamp
    assert restored[config.QC_MASTER_FILE].iloc[0]["Start Time"] == time(8, 0, 30)
    assert restored[config.QC_MASTER_FILE].iloc[0]["QC No."] == "001"
    assert restored[config.QC_OPERATOR_MASTER_FILE].iloc[0]["End Time"] == time(9, 30)
    delay = restored[config.DELAY_MASTER_FILE].iloc[0]
    assert delay["From Time"] == datetime.fromisoformat(stamp) and pd.isna(delay["To Time"])

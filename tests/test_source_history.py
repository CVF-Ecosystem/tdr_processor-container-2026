"""The fingerprint index may suppress a source only with evidence of a match."""

import csv
import os
import shutil
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from core_processor import auto_process_input_folder
from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.corrections import (
    compare_revision, correction_history, keep_current, list_issues, save_changes, undo_correction,
)
from utils.output_store import DATABASE, REPORTS, SUMMARY, TARGETS, check_history, digest
from utils.report_versions import outdated_count


ASKED = "chọn sửa chuyến cũ hay là chuyến khác"


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "in"
    folder.mkdir()
    path = folder / "a.xlsx"
    workbook(path, voyage="001")
    return ReportProcessor(output_dir=tmp_path / "out"), path


def drop_index(root):
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        conn.execute("DROP TABLE _tdr_sources")


@pytest.mark.parametrize("workers", [1, 3])
def test_identical_copy_in_batch_and_later(source, workers):
    proc, path = source
    copy = path.with_name("a (1).xlsx")
    shutil.copyfile(path, copy)
    result = proc.process_tdr_files([path, copy], max_workers=workers)
    assert result["processed_count"] == result["skipped_count"] == 1
    assert result["skipped_details"][0]["duplicate_of"] == path.name
    before = digest(proc.output_dir / DATABASE)
    for overwrite in (True, False):
        again = proc.process_tdr_files([copy], max_workers=workers, overwrite=overwrite)
        assert not again["processed_count"]
        assert path.name in again["skipped_details"][0]["reason"]
        assert digest(proc.output_dir / DATABASE) == before
    assert check_history(proc.output_dir)[0] == {path.name}


def test_auto_folder_uses_content_and_preserves_different_reports(source):
    proc, path = source
    other = path.with_name("a .xlsx")
    workbook(other, voyage="002")
    shutil.copyfile(path, path.with_name("z.xlsx"))
    result = auto_process_input_folder(path.parent, proc.output_dir)
    assert result["processed_count"] == 2
    assert result["duplicate_count"] == 1 and result["duplicate_files"] == ["z.xlsx"]
    assert not result["errors"]
    assert len(list(path.parent.glob("*.xlsx"))) == 3


def test_legacy_replay_records_only_verified_hash_and_checks_it_first(source, monkeypatch):
    proc, path = source
    root = proc.output_dir
    assert proc.process_tdr_files([path])["processed_count"] == 1
    drop_index(root)
    other = path.with_name("0-copy.xlsx")
    shutil.copyfile(path, other)
    before = {p: digest(root / p) for p in TARGETS - {DATABASE} if (root / p).exists()}
    result = proc.process_tdr_files([other, path], max_workers=3)
    assert not result.get("export_failed") and result["processed_count"] == 0
    assert result["skipped_count"] == 2
    assert check_history(root) == ({path.name}, {path.name: digest(path)})
    assert before == {p: digest(root / p) for p in before}
    monkeypatch.setattr(ReportProcessor, "_process_single_file", lambda *_: pytest.fail("parsed twice"))
    again = proc.process_tdr_files([path])
    assert again["skipped_details"][0]["reason"] == "Đã được xử lý trước đó"


@pytest.mark.parametrize("change", ["input", "sql", "csv", "excel", "qc"])
def test_legacy_difference_is_replaced_by_the_excel_or_asked_about(source, change, monkeypatch):
    proc, path = source
    root = proc.output_dir
    if change == "qc":
        def parse(worker, file):
            row = {"Filename": file.name, "Vessel Name": "SAMPLE", "Voyage": "001"}
            worker.all_vessel_dfs.append(pd.DataFrame([row]))
            worker.all_qc_dfs.append(pd.DataFrame([{**row, "QC No.": "CRANE1", "Total Conts": 1}]))
            return True

        monkeypatch.setattr(ReportProcessor, "_process_single_file", parse)
    assert proc.process_tdr_files([path])["processed_count"] == 1
    drop_index(root)
    if change == "input":
        workbook(path, voyage="009")
    elif change == "excel":
        with closing(openpyxl.load_workbook(root / SUMMARY)) as book:
            row = list(book.active.values)[0]
            book.active.cell(2, row.index("Voyage") + 1).value = "009"
            book.save(root / SUMMARY)
    elif change == "csv":
        text = root / "data_csv/vessel_summary.csv"
        data = text.read_bytes()
        assert b"SAMPLE" in data
        text.write_bytes(data.replace(b"SAMPLE", b"CHANGE"))
    else:
        with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
            if change == "qc":
                conn.execute('UPDATE qc_productivity SET "Total Conts" = 999')
            else:
                conn.execute("UPDATE vessel_summary SET Voyage = '009'")
    before = digest(root / DATABASE)
    result = proc.process_tdr_files([path])
    assert not result.get("export_failed")
    if change in ("input", "sql"):
        assert ASKED in result["skipped_details"][0]["reason"]
        assert digest(root / DATABASE) == before and check_history(root)[1] == {}
        return
    assert result["processed_count"] == result["replaced_count"] == 1
    assert check_history(root) == ({path.name}, {path.name: digest(path)})
    assert pd.read_csv(root / "data_csv/vessel_summary.csv")["Voyage"].astype(str).tolist() in (["001"], ["1"])
    if change == "qc":
        assert pd.read_csv(root / "data_csv/qc_productivity.csv")["Total Conts"].tolist() == [1]


START = datetime(2026, 1, 1, 8)
LATER_COLUMNS = {"Break Check", "Break time (hrs)", "Wait (hrs)", "Wait Reason", "Review Confirmed",
                 "Formula Version", "QC Check", "Excluded (hrs)"}
OLD_RESULTS = {"Vessel Moves/Net Hour", "Net working (hrs)", "Net moves/h",
               "Total Stop Time (hrs)"}


def crane_report(path):
    """Seven gross hours, a one hour break, and crane hours beyond two decimals."""
    workbook(path, voyage="001")
    with closing(openpyxl.load_workbook(path)) as book:
        ws = book.active
        ws["B7"], ws["E7"] = "Commenced discharge:", START
        ws["B8"], ws["E8"] = "Completed loading:", START + timedelta(hours=7)
        ws["B10"], ws["B15"] = "Break Time", "Total stop"
        for column, label in zip("CDEIJK", ("From", "To", "Hours") * 2):
            ws[column + "11"] = label
        ws["C12"], ws["D12"] = START + timedelta(hours=2), START + timedelta(hours=3)
        ws["E12"] = ws["E15"] = timedelta(hours=1)
        ws["K15"] = timedelta()
        ws["B41"] = "CRANES PRODUCTIVITY"
        worked = timedelta(hours=7, minutes=10)
        for column, label, value in zip(
            "BCDEFK",
            ("QC No.", "Start", "End", "Gross working", "Delay times", "Total (Conts)"),
            ("GW01", START, START + worked, worked, timedelta(), 150),
        ):
            ws[column + "42"], ws[column + "44"] = label, value
        book.save(path)


def age_store(root):
    """Rewrite all three copies the way releases before the formula version left them."""
    def aged(rows):
        rows = [list(row) for row in rows]
        keep = [i for i, key in enumerate(rows[0]) if key not in LATER_COLUMNS]
        head = [rows[0][i] for i in keep]
        result = [head]
        for row in rows[1:]:
            values = [row[i] for i in keep]
            for i, key in enumerate(head):
                if key in OLD_RESULTS:
                    values[i] = 1.5
                elif key == "Gross working (hrs)":
                    values[i] = round(float(values[i]), 2)
            result.append(values)
        return result

    for name, sheet, table in REPORTS:
        path = root / "data_excel" / name
        if not path.exists():
            continue
        with closing(openpyxl.load_workbook(path)) as book:
            ws = book[sheet]
            rows = aged(ws.values)
            ws.delete_rows(1, ws.max_row)
            for row in rows:
                ws.append(row)
            book.save(path)
        path = root / "data_csv" / (table + ".csv")
        with path.open(encoding="utf-8-sig", newline="") as text:
            rows = aged(csv.reader(text))
        with path.open("w", encoding="utf-8-sig", newline="") as text:
            csv.writer(text).writerows(rows)
        with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
            cursor = conn.execute(f'SELECT * FROM "{table}"')
            rows = aged([[c[0] for c in cursor.description], *cursor])
            conn.execute(f'DROP TABLE "{table}"')
            conn.execute(f'CREATE TABLE "{table}" ({", ".join(chr(34) + c + chr(34) for c in rows[0])})')
            conn.executemany(f'INSERT INTO "{table}" VALUES ({",".join("?" * len(rows[0]))})', rows[1:])
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '\\_tdr%' ESCAPE '\\' AND type='table'").fetchall():
            conn.execute(f'DROP TABLE "{table}"')


@pytest.fixture
def old_store(source):
    proc, path = source
    crane_report(path)
    result = proc.process_tdr_files([path], confirm_review=lambda *_: True)
    assert result["processed_count"] == 1
    age_store(proc.output_dir)
    assert outdated_count(proc.output_dir) == 1 and check_history(proc.output_dir)[1] == {}
    frame = pd.read_csv(proc.data_csv_dir / "qc_productivity.csv")
    assert frame["Gross working (hrs)"].tolist() == [7.17] and "QC Check" not in frame
    return proc, path


@pytest.mark.parametrize("overwrite", [False, True])
def test_store_of_an_earlier_release_is_verified_and_recalculated(old_store, overwrite):
    proc, path = old_store
    root = proc.output_dir
    result = proc.process_tdr_files([path], overwrite=overwrite, confirm_review=lambda *_: True)
    assert result["processed_count"] == 1, result["skipped_details"]
    assert result["outdated_count"] == 0 and "cách cũ" not in result["message"]
    assert check_history(root) == ({path.name}, {path.name: digest(path)})
    for frame in (pd.read_csv(proc.data_csv_dir / "qc_productivity.csv"),
                  pd.read_excel(root / "data_excel" / REPORTS[1][0])):
        assert frame["Total Conts"].tolist() == [150]
        assert frame["Net working (hrs)"].round(2).tolist() == [7.17]
    before = digest(root / DATABASE)
    assert not proc.process_tdr_files([path])["processed_count"]
    assert digest(root / DATABASE) == before


@pytest.mark.parametrize("cell,value", [
    ("E6", START + timedelta(hours=9)),
    ("K44", 151),
    ("C44", START + timedelta(minutes=30)),
    ("E44", timedelta(hours=7, minutes=11)),
    ("E15", timedelta(hours=3)),
])
@pytest.mark.parametrize("overwrite", [False, True])
def test_excel_corrected_by_hand_replaces_the_report_of_an_earlier_release(old_store, cell, value, overwrite):
    proc, path = old_store
    root = proc.output_dir
    with closing(openpyxl.load_workbook(path)) as book:
        assert book.active[cell].value != value
        book.active[cell] = value
        book.save(path)
    result = proc.process_tdr_files([path], overwrite=overwrite, confirm_review=lambda *_: True)
    assert result["processed_count"] == result["replaced_count"] == 1 and result["outdated_count"] == 0
    assert check_history(root) == ({path.name}, {path.name: digest(path)})
    undo_correction(root, correction_history(root)[0]["id"])
    assert net_hours(root) == [6] and outdated_count(root) == 1


def held_revision(proc, path, **cells):
    """Import another Excel of the voyage. The old store cannot tell which of the two is newer."""
    other = path.with_name("other.xlsx")
    with closing(openpyxl.load_workbook(path)) as book:
        for cell, value in cells.items():
            book.active[cell] = value
        book.save(other)
    assert not proc.process_tdr_files([other])["processed_count"]
    issue, = [i for i in list_issues(proc.output_dir) if i["id"].startswith("pending:")]
    assert issue["conflict"]
    return issue["id"], compare_revision(proc.output_dir, issue["id"]), other


def net_hours(root):
    return pd.read_csv(root / "data_csv/vessel_summary.csv")["Net Working (hrs)"].tolist()


def test_changed_report_of_an_earlier_release_can_be_chosen_and_undone(old_store):
    proc, path = old_store
    root = proc.output_dir
    issue, preview, other = held_revision(
        proc, path, B30="Grand Total", N30=150, D12=START + timedelta(hours=4), E12=timedelta(hours=2), E15=timedelta(hours=2))
    assert preview["figures"][:2] == ["Tàu · Giờ Net · Đang dùng 6 · Excel mới 5",
                                      "Tàu · Tổng container · Đang dùng 0 · Excel mới 150"]
    save_changes(root, issue, {}, replace_id=preview["report_id"])
    assert net_hours(root) == [5] and outdated_count(root) == 0
    assert check_history(root) == ({path.name}, {path.name: digest(other)})
    assert not [i for i in list_issues(root) if i["id"].startswith("pending:")]
    undo_correction(root, correction_history(root)[0]["id"])
    assert net_hours(root) == [6] and check_history(root)[0] == {path.name}


def test_choice_on_an_earlier_release_is_refused_after_its_figures_change(old_store):
    proc, path = old_store
    root = proc.output_dir
    issue, preview, _ = held_revision(proc, path, B30="Grand Total", N30=150, E15=timedelta(hours=2))
    assert compare_revision(root, issue)["report_id"] == preview["report_id"]
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        conn.execute('UPDATE vessel_summary SET "Net Working (hrs)" = 4')
    with pytest.raises(ValueError, match="đã đổi"):
        save_changes(root, issue, {}, replace_id=preview["report_id"])


def test_report_of_an_earlier_release_can_be_kept(old_store):
    proc, path = old_store
    root = proc.output_dir
    before = digest(root / DATABASE)
    issue, preview, other = held_revision(proc, path, C44=START + timedelta(minutes=30))
    assert preview["figures"] == ["Cẩu · GW01 · Bắt đầu · Đang dùng 08:00 · Excel mới 08:30"]
    keep_current(root, issue, preview["report_id"])
    assert not proc.process_tdr_files([other])["processed_count"]
    assert not list_issues(root) and digest(root / DATABASE) == before


def test_berthing_time_corrected_in_excel(old_store):
    proc, path = old_store
    root = proc.output_dir
    cells = dict(O5=START - timedelta(hours=1), B30="Grand Total", N30=150)
    issue, preview, other = held_revision(proc, path, **cells)
    assert preview["figures"][0] == "Tàu · ATB · Đang dùng 01/01/2026 08:00 · Excel mới 01/01/2026 07:00"
    keep_current(root, issue, preview["report_id"])
    with closing(openpyxl.load_workbook(other)) as book:
        book.active["Z99"] = "same file name as the report in use"
        book.save(path)
    assert proc.process_tdr_files([path])["replaced_count"] == 1
    assert pd.read_csv(root / "data_csv/vessel_summary.csv")["ATB"].tolist() == ["2026-01-01 07:00:00"]


def test_equal_main_figures_point_to_the_reason(old_store):
    proc, path = old_store
    _, preview, _ = held_revision(proc, path, E6=START + timedelta(hours=9))
    assert preview["figures"] == ["Tàu · ATD · Đang dùng 01/01/2026 16:00 · Excel mới 01/01/2026 17:00"]
    with closing(sqlite3.connect(proc.output_dir / DATABASE)) as conn:
        from utils.source_history import revision_differences
        assert revision_differences(conn, "missing.xlsx", {}) == [
            "Giờ, container, cẩu và ngưng của hai bản giống nhau. Xem lý do bên dưới."]


@pytest.fixture
def frozen(tmp_path):
    """Made-up reports, and the store that release 2c67dd9 itself wrote from them."""
    with zipfile.ZipFile(Path(__file__).parent / "fixtures" / "store_2c67dd9.zip") as archive:
        archive.extractall(tmp_path)
    return tmp_path / "outputs", tmp_path / "in"


@pytest.mark.parametrize("name,cell,hour", [("2 thieu To.xlsx", "D12", 3), ("3 thieu From.xlsx", "C12", 2)])
def test_hour_filled_in_excel_reaches_a_store_written_by_2c67dd9(frozen, name, cell, hour):
    root, folder = frozen
    proc = ReportProcessor(output_dir=root)
    assert net_hours(root) == [6, 0, 0] and check_history(root)[1] == {}
    with closing(openpyxl.load_workbook(folder / name)) as book:
        book.active[cell] = START + timedelta(hours=hour)
        book.active["E12"] = book.active["E15"] = timedelta(hours=1)
        book.save(folder / name)
    result = proc.process_tdr_files([folder / name])
    assert result["processed_count"] == result["replaced_count"] == 1
    stored = pd.read_csv(root / "data_csv/vessel_summary.csv").set_index("Filename")["Net Working (hrs)"]
    assert stored[name] == stored["1 sach.xlsx"] == 6 and len(stored) == 3
    assert not proc.process_tdr_files([folder / name])["processed_count"]


def test_hour_filled_in_the_application_reaches_a_store_written_by_2c67dd9(frozen):
    root, folder = frozen
    path = folder / "2 thieu To.xlsx"
    assert ReportProcessor(output_dir=root).process_tdr_files([path])["processed_count"] == 1
    issue, = [i["id"] for i in list_issues(root) if i["scope"] == "Giờ ngưng"]
    save_changes(root, issue, {"D12": "01/01/2026 11:00"})
    assert sorted(net_hours(root)) == [0, 6, 6]


def test_opening_a_store_written_by_2c67dd9_changes_nothing(frozen):
    root, folder = frozen
    before = {p: digest(p) for p in root.rglob("*") if p.is_file()}
    assert outdated_count(root) == 3 and list_issues(root) == [] and correction_history(root) == []
    assert {p: digest(p) for p in before} == before


def test_unchanged_excel_is_recalculated_in_a_store_written_by_2c67dd9(frozen):
    root, folder = frozen
    result = ReportProcessor(output_dir=root).process_tdr_files(sorted(folder.glob("*.xlsx")))
    assert result["processed_count"] == 3 and result["outdated_count"] == 0, result["skipped_details"]
    stored = pd.read_csv(root / "data_csv/vessel_summary.csv").set_index("Filename")["Net Working (hrs)"]
    assert stored["1 sach.xlsx"] == 6 and stored.isna().sum() == 2
    assert {i["filename"] for i in list_issues(root)} == {"2 thieu To.xlsx", "3 thieu From.xlsx"}


@pytest.mark.parametrize("name", ["csv", "sql", "excel"])
def test_store_of_an_earlier_release_is_repaired_from_the_excel(old_store, name):
    proc, path = old_store
    root = proc.output_dir
    if name == "csv":
        text = root / "data_csv/qc_productivity.csv"
        text.write_bytes(text.read_bytes().replace(b"150", b"151"))
    elif name == "sql":
        with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
            conn.execute('UPDATE qc_productivity SET "Total Conts" = 151')
    else:
        target = root / "data_excel" / REPORTS[1][0]
        with closing(openpyxl.load_workbook(target)) as book:
            ws = book.active
            ws.cell(2, [c.value for c in ws[1]].index("Total Conts") + 1).value = 151
            book.save(target)
    result = proc.process_tdr_files([path], overwrite=True, confirm_review=lambda *_: True)
    assert result["processed_count"] == result["replaced_count"] == 1
    assert pd.read_csv(proc.data_csv_dir / "qc_productivity.csv")["Total Conts"].tolist() == [150]
    assert pd.read_excel(root / "data_excel" / REPORTS[1][0])["Total Conts"].tolist() == [150]


@pytest.mark.parametrize("overwrite", [False, True])
def test_resaved_namesake_in_the_same_batch_is_counted_once(old_store, overwrite):
    proc, path = old_store
    other = path.parent / "resaved" / path.name
    other.parent.mkdir()
    with closing(openpyxl.load_workbook(path)) as book:
        book.active["Z99"] = "note"
        book.save(other)
    assert digest(other) != digest(path)
    for _ in range(2):
        result = proc.process_tdr_files([path, other], overwrite=overwrite, confirm_review=lambda *_: True)
        assert not result.get("export_failed"), result["message"]
        with closing(sqlite3.connect(proc.output_dir / DATABASE)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM vessel_summary").fetchone() == (1,)


def test_old_report_waiting_for_confirmation_stays_listed(old_store):
    proc, path = old_store
    root = proc.output_dir
    result = proc.process_tdr_files([path])
    detail = result["skipped_details"][0]
    assert detail["needs_review"] and detail["reason"].startswith("Đang giữ số cũ.")
    assert result["review_count"] == 1
    assert [i["filename"] for i in list_issues(root)] == [path.name]
    assert check_history(root) == ({path.name}, {}) and outdated_count(root) == 1
    confirmed = proc.process_tdr_files([path], confirm_review=lambda *_: True)
    assert confirmed["processed_count"] == 1 and outdated_count(root) == 0
    assert check_history(root)[1] == {path.name: digest(path)}


def test_calculated_value_still_counts_under_the_current_formula(old_store):
    proc, path = old_store
    root = proc.output_dir
    assert proc.process_tdr_files([path], confirm_review=lambda *_: True)["processed_count"] == 1
    drop_index(root)
    with closing(sqlite3.connect(root / DATABASE)) as conn, conn:
        conn.execute('UPDATE qc_productivity SET "Net working (hrs)" = 1')
    result = proc.process_tdr_files([path], overwrite=True, confirm_review=lambda *_: True)
    assert result["replaced_count"] == 1
    assert pd.read_csv(proc.data_csv_dir / "qc_productivity.csv")["Net working (hrs)"].round(2).tolist() == [7.17]


def test_dashboard_recovers_on_first_read_after_interruption(source, monkeypatch):
    import dashboard_api as web

    proc, path = source
    root = proc.output_dir
    assert proc.process_tdr_files([path])["processed_count"] == 1
    other = path.with_name("new.xlsx")
    workbook(other, voyage="002")
    replace = Path.replace

    def stop(src, dest):
        if dest == root / SUMMARY and "new" in src.parts:
            raise KeyboardInterrupt()
        return replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", stop)
        with pytest.raises(KeyboardInterrupt):
            proc.process_tdr_files([other])
    monkeypatch.setenv("TDR_AUTH_DISABLED", "true")
    monkeypatch.setattr(web, "DB_PATH", root / DATABASE)
    monkeypatch.setattr(web, "CSV_DIR", root / "data_csv")
    client = web.app.test_client()
    assert client.get("/api/data").get_json()["meta"]["vesselCount"] == 1
    assert check_history(root)[0] == {path.name}
    assert proc.process_tdr_files([other])["processed_count"] == 1
    assert client.get("/api/meta").get_json()["vesselCount"] == 2

def test_pivot_zeros_from_other_files_are_not_revisions():
    from utils.source_history import _row

    columns = ["Filename", "Full_20", "Full_40", "Total Conts"]
    pivot = _row(columns, ["a.xlsx", 3, 0, 3], wide=True)
    single = _row(["Filename", "Full_20", "Total Conts"], ["a.xlsx", 3, 3], wide=True)
    assert pivot == single
    assert _row(columns, ["a.xlsx", 3, 1, 3], wide=True) != single
    assert _row(["Voyage"], ["001"]) != _row(["Voyage"], ["1"])
    assert _row(["Voyage"], ["1.0"]) != _row(["Voyage"], ["1"])


@pytest.mark.skipif(os.name != "nt", reason="Windows denies replacement of an open SQLite file")
def test_watch_retries_after_real_dashboard_reader_releases_database(source, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from main import App
    from utils import output_store as store
    from utils.watcher import Watcher

    _, path = source
    base = path.parent.parent
    proc = ReportProcessor(output_dir=base / "outputs")
    first = base / "first.xlsx"
    workbook(first, voyage="different")
    assert proc.process_tdr_files([first])["processed_count"] == 1
    now = [10.0]
    monkeypatch.setattr(store, "REPLACE_DELAYS", ())
    monkeypatch.setattr("utils.watcher.time.monotonic", lambda: now[0])
    watcher = Watcher(path.parent, settle_seconds=0)
    watcher.start()
    app = SimpleNamespace(
        watcher=watcher, _watch_in_flight=True, update_status=Mock(), update_progress=Mock(),
        after=lambda delay, fn, *args: fn(*args), set_gui_state=Mock(), on_processing_complete=Mock(),
    )

    def dispatch():
        batch = watcher.ready_files()
        assert list(batch) == [path]
        watcher.mark_dispatched(batch)
        App.processing_worker(app, list(batch), base, False, watched_batch=batch)

    uri = (proc.output_dir / DATABASE).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        assert conn.execute("SELECT count(*) FROM vessel_summary").fetchone() == (1,)
        dispatch()
        app.on_processing_complete.assert_not_called()
        assert watcher.ready_files() == {}
        assert check_history(proc.output_dir)[0] == {first.name}
    now[0] += 2
    dispatch()
    assert app.on_processing_complete.call_args.args[0]["processed_count"] == 1
    assert check_history(proc.output_dir)[0] == {first.name, path.name}
    assert watcher.ready_files() == {}


@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_reprocess_does_not_claim_a_stale_digest(source, reverse):
    proc, path = source
    assert proc.process_tdr_files([path])["processed_count"] == 1
    other = path.with_name("copy.xlsx")
    shutil.copyfile(path, other)
    workbook(path, voyage="DIFFERENT")
    batch = [other, path] if reverse else [path, other]
    result = proc.process_tdr_files(batch, overwrite=True, max_workers=2)
    # A renamed copy of the original remains a duplicate. Only the user can place the other voyage.
    assert result["processed_count"] == 0 and result["skipped_count"] == 2
    assert [x["duplicate_of"] for x in result["skipped_details"] if x.get("duplicate_of")] == [path.name]
    assert check_history(proc.output_dir)[1] == {path.name: digest(other)}
    assert proc.process_tdr_files([path], approval=(path, digest(path), "add"))["processed_count"] == 1
    hashes = check_history(proc.output_dir)[1]
    assert len(hashes) == 2 and hashes[path.name] == digest(other)
    assert set(hashes.values()) == {digest(p) for p in batch}


def test_changing_copy_is_not_marked_as_already_imported(source, monkeypatch):
    proc, path = source
    assert proc.process_tdr_files([path])["processed_count"] == 1
    other = path.with_name("copy.xlsx")
    shutil.copyfile(path, other)
    parse = ReportProcessor._process_single_file

    def change(worker, file):
        success = parse(worker, file)
        workbook(file, voyage="CHANGED")
        return success

    with monkeypatch.context() as patch:
        patch.setattr(ReportProcessor, "_process_single_file", change)
        result = proc.process_tdr_files([other], max_workers=2)
    detail = result["skipped_details"][0]
    assert detail["retryable"] and "duplicate_of" not in detail
    assert proc.process_tdr_files([other])["processed_count"] == 1


def test_identical_same_basename_multiple_directories(source):
    proc, path = source
    other = path.parent.parent / path.name
    shutil.copyfile(path, other)
    result = proc.process_tdr_files([path, other], max_workers=2)
    assert result["processed_count"] == result["skipped_count"] == 1
    assert check_history(proc.output_dir)[0] == {path.name}

from contextlib import closing
import sqlite3
from datetime import datetime, timedelta

import openpyxl
import pandas as pd
import pytest

from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.corrections import (
    compare_revision, correction_history, edit_fields, export_issues, keep_current,
    list_issues, save_changes, undo_correction,
)
from utils.output_store import DATABASE, SUMMARY, TARGETS, digest


def data(tmp_path, monkeypatch, missing=False):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "incoming"
    src.mkdir()
    path = src / "sample.xlsx"
    workbook(path)
    start = datetime(2026, 1, 1, 8)
    with closing(openpyxl.load_workbook(path)) as book:
        ws = book.active
        if missing:
            ws["E6"] = None
        ws["B7"], ws["E7"] = "Commenced discharge:", start
        ws["B8"], ws["E8"] = "Completed loading:", start + timedelta(hours=7)
        ws["B10"] = "Break Time"
        for col in (3, 9):
            for offset, label in enumerate(["From", "To", "Hours"]):
                ws.cell(11, col + offset, label)
        ws["I12"] = start + timedelta(hours=2)
        ws["B15"] = "Total stop"
        ws["K15"] = timedelta(hours=-5)
        book.save(path)
    root = tmp_path / "results"
    return path, root, ReportProcessor(output_dir=root)


def test_correct_break_in_app_and_replay(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch)
    original = digest(path)
    result = p.process_tdr_files([path])
    assert result["processed_count"] == result["review_count"] == 1
    issue = next(i for i in list_issues(root) if i["scope"] == "Giờ ngưng")
    assert "âm" in issue["reason"] and issue["filename"] == path.name
    key = issue["id"]
    assert "J12" in issue["location"]
    assert any(f["cell"] == "J12" for f in edit_fields(root, key))
    assert export_issues(root, tmp_path / "issues.xlsx") == 2
    for target in (path, root / SUMMARY):
        with pytest.raises(ValueError):
            export_issues(root, target)
    with pytest.raises(ValueError):
        save_changes(root, key, {"J12": "01/01/2026 09:00"})
    assert "Đã cập nhật" in save_changes(root, key, {"J12": "01/01/2026 11:00"})
    with pytest.raises(ValueError):
        save_changes(root, key, {"J12": "01/01/2026 11:30"})
    assert [i["scope"] for i in list_issues(root)] == ["QC"]
    assert digest(path) == original
    for overwrite in (False, True):
        assert p.process_tdr_files([path], overwrite=overwrite)["processed_count"] == 0
    with closing(sqlite3.connect(root / DATABASE)) as db:
        assert db.execute("SELECT COUNT(*) FROM _tdr_edits").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM _tdr_versions WHERE active=0").fetchone()[0] == 1
        for frame in (pd.read_sql_query("SELECT * FROM vessel_summary", db), pd.read_excel(root / SUMMARY),
                      pd.read_csv(p.data_csv_dir / "vessel_summary.csv")):
            assert frame["Net Working (hrs)"].tolist() == [6]
    current = list_issues(root)[0]["id"]
    assert any(f["cell"] == "J12" and "11:00" in f["value"] for f in edit_fields(root, current))


def test_fix_pending_without_reimport(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch, missing=True)
    result = p.process_tdr_files([path])
    assert not result["processed_count"] and result["review_count"] == 1
    issue, = list_issues(root)
    assert "ATD" in issue["reason"]
    assert issue["voyage"] == "01S" and issue["vessel"]
    key = issue["id"]
    save_changes(root, key, {"E6": "01/01/2026 16:00", "J12": "01/01/2026 11:00"})
    assert pd.read_excel(root / SUMMARY)["Net Working (hrs)"].tolist() == [6]
    assert [i["scope"] for i in list_issues(root)] == ["QC"]
    assert not p.process_tdr_files([path])["processed_count"]


def test_change_during_review_and_failed_publication(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch)
    p.process_tdr_files([path])
    key = list_issues(root)[0]["id"]
    before = digest(root / DATABASE)
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise OSError("Cannot save")
        m.setattr(ReportProcessor, "_save_csv_files", fail)
        with pytest.raises(OSError):
            save_changes(root, key, {"J12": "01/01/2026 11:00"})
    assert digest(root / DATABASE) == before
    workbook(path, voyage="other")
    with pytest.raises(ValueError, match="đã đổi"):
        save_changes(root, key, {"J12": "01/01/2026 11:00"})
    assert digest(root / DATABASE) == before


@pytest.mark.parametrize("incoming,legacy", [("01S", False), ("02S", False), ("01S", True)])
def test_corrected_trip_holds_both_voyages_for_review(tmp_path, monkeypatch, incoming, legacy):
    from tests.test_report_versions import revision
    from utils.report_versions import saved_at
    import json

    path, root, processor = data(tmp_path, monkeypatch)
    revision(path, 9, voyage="01S")
    later = revision(path.with_name("later.xlsx"), 11, voyage=incoming, depart=17)
    assert processor.process_tdr_files([path])["processed_count"] == 1
    key = list_issues(root)[0]["id"]
    save_changes(root, key, {"E3": "02S", "E6": "01/01/2026 18:00"})
    with closing(sqlite3.connect(root / DATABASE)) as db:
        stamp, edited, changes = db.execute(
            "SELECT modified, saved, changes FROM _tdr_versions JOIN _tdr_edits USING(report_id) WHERE active=1"
        ).fetchone()
        assert stamp == saved_at(path) and stamp != edited
        if legacy:
            trail = json.loads(changes)
            trail[0].pop("previous_pair")
            db.execute("UPDATE _tdr_edits SET changes=?", (json.dumps(trail),))
            db.commit()
    # Existing break and QC warnings refer to the same active report.
    before = list_issues(root)
    assert {i["scope"] for i in before} == {"Giờ ngưng", "QC"}
    for overwrite in (False, True):
        result = processor.process_tdr_files([later], overwrite=overwrite)
        assert result["processed_count"] == 0 and result["review_count"] == 2
        issues = list_issues(root)
        assert [i for i in issues if i["id"].startswith("live:")] == before
        pending, = [i for i in issues if i["id"].startswith("pending:")]
        assert pending["filename"] == later.name and "đã sửa trong ứng dụng" in pending["reason"]
        with pytest.raises(ValueError, match="đối chiếu"):
            save_changes(root, pending["id"], {"E6": "01/01/2026 20:00"})
        current = pd.read_excel(root / SUMMARY)
        assert current["Voyage"].tolist() == ["02S"]
        assert current["Portstay (hrs)"].tolist() == [10]
    different = revision(path.with_name("different.xlsx"), 12, voyage="03S")
    assert processor.process_tdr_files([different])["processed_count"] == 1


def test_edit_keeps_prior_date_confirmation(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch)
    with closing(openpyxl.load_workbook(path)) as book:
        book.active["E6"] = datetime(2026, 1, 10, 16)
        book.save(path)
    assert p.process_tdr_files([path], confirm_review=lambda *_: True)["processed_count"] == 1
    issue = next(row for row in list_issues(root) if row["scope"] == "Giờ ngưng")
    before = pd.read_excel(root / SUMMARY)["Review Confirmed"][0]
    assert "hơn 7 ngày" in before
    save_changes(root, issue["id"], {"J12": "01/01/2026 11:00"})
    assert pd.read_excel(root / SUMMARY)["Review Confirmed"][0] == before
    edited = list_issues(root)[0]["id"]
    with pytest.raises(ValueError, match="hơn 7 ngày"):
        save_changes(root, edited, {"E6": "11/01/2026 16:00"})


def test_audit_export_and_undo_even_after_voyage_changes(tmp_path, monkeypatch):
    from utils.report_versions import REVISION, REVISION_DETAIL

    path, root, p = data(tmp_path, monkeypatch)
    original = digest(path)
    p.process_tdr_files([path])
    issue_id = list_issues(root)[0]["id"]
    save_changes(root, issue_id, {"E3": "02S", "J12": "01/01/2026 11:00"})
    audit, = correction_history(root)
    assert audit["active"] and audit["undoable"] and "01S → 02S" in audit["reason"]
    with closing(sqlite3.connect(root / DATABASE)) as db:
        for frame in (pd.read_sql_query("SELECT * FROM vessel_summary", db), pd.read_excel(root / SUMMARY),
                      pd.read_csv(p.data_csv_dir / "vessel_summary.csv")):
            assert frame["Voyage"].tolist() == ["02S"]
            assert "J12" in frame[REVISION][0]
            assert "01S → 02S" in frame[REVISION_DETAIL][0]
    checklist = tmp_path / "checklist.xlsx"
    export_issues(root, checklist)
    with closing(openpyxl.load_workbook(checklist)) as book:
        assert book["Lịch sử sửa"]["F2"].value == audit["reason"]
    before = {f: digest(root / f) for f in TARGETS if (root / f).exists()}
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("Cannot save")
        patch.setattr(ReportProcessor, "_save_csv_files", fail)
        with pytest.raises(OSError):
            undo_correction(root, audit["id"])
    assert all(digest(root / f) == digest_before for f, digest_before in before.items())
    assert correction_history(root) == [audit]
    undo_correction(root, audit["id"])
    assert pd.read_excel(root / SUMMARY)["Voyage"].tolist() == ["01S"]
    assert not correction_history(root)[0]["active"]
    assert any(row["scope"] == "Giờ ngưng" for row in list_issues(root))
    with pytest.raises(ValueError):
        undo_correction(root, audit["id"])
    assert digest(path) == original


def test_replace_held_file_only_with_explicit_current_revision(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch)
    p.process_tdr_files([path])
    held = path.with_name("revised.xlsx")
    workbook(held)
    with closing(openpyxl.load_workbook(held)) as book:
        book.active["E6"] = None
        book.save(held)
    assert not p.process_tdr_files([held])["processed_count"]
    pending = next(row for row in list_issues(root) if row["id"].startswith("pending:"))
    preview = compare_revision(root, pending["id"])
    assert preview["filename"] == path.name
    with pytest.raises(ValueError, match="đối chiếu"):
        save_changes(root, pending["id"], {"E6": "01/01/2026 21:00"})
    with pytest.raises(ValueError, match="đã đổi"):
        save_changes(root, pending["id"], {"E6": "01/01/2026 21:00"}, replace_id="stale")
    digest_before = digest(held)
    save_changes(root, pending["id"], {"E6": "01/01/2026 21:00"}, replace_id=preview["report_id"])
    saved, = correction_history(root)
    assert pd.read_excel(root / SUMMARY)["Portstay (hrs)"].tolist() == [13]
    assert not any(r["id"] == pending["id"] for r in list_issues(root))
    undo_correction(root, saved["id"])
    assert pd.read_excel(root / SUMMARY)["Portstay (hrs)"].tolist() == [8]
    assert not p.process_tdr_files([held])["processed_count"]
    assert digest(held) == digest_before


def test_compare_and_keep_corrected_report_by_candidate_bytes(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch)
    p.process_tdr_files([path])
    save_changes(root, list_issues(root)[0]["id"], {"J12": "01/01/2026 11:00"})
    held = path.with_name("revised.xlsx")
    workbook(held)
    p.process_tdr_files([held])
    pending = next(row for row in list_issues(root) if row["id"].startswith("pending:"))
    preview = compare_revision(root, pending["id"])
    assert "11:00" in preview["edited"][0]
    before = digest(root / DATABASE)
    keep_current(root, pending["id"], preview["report_id"])
    copy = held.with_name("revised-renamed.xlsx")
    copy.write_bytes(held.read_bytes())
    assert not p.process_tdr_files([copy], overwrite=True)["processed_count"]
    assert not any(row["id"].startswith("pending:") for row in list_issues(root))
    assert digest(root / DATABASE) == before
    alternative = held.with_name("revised-again.xlsx")
    workbook(alternative)
    with closing(openpyxl.load_workbook(alternative)) as book:
        book.active["E6"] = datetime(2026, 1, 1, 21)
        book.save(alternative)
    p.process_tdr_files([alternative])
    pending = next(row for row in list_issues(root) if row["id"].startswith("pending:"))
    preview = compare_revision(root, pending["id"])
    save_changes(root, pending["id"], {}, replace_id=preview["report_id"])
    assert pd.read_excel(root / SUMMARY)["Portstay (hrs)"].tolist() == [13]
    undo_correction(root, correction_history(root)[0]["id"])
    assert pd.read_excel(root / SUMMARY)["Net Working (hrs)"].tolist() == [6]


def test_pending_missing_source_resolved_only_for_same_voyage(tmp_path, monkeypatch):
    path, root, p = data(tmp_path, monkeypatch, missing=True)
    p.process_tdr_files([path])
    assert len(list_issues(root)) == 1
    good = path.with_name("corrected-source.xlsx")
    workbook(good, voyage="02S")
    path.unlink()
    p.process_tdr_files([good])
    assert any(row["id"].startswith("pending:") for row in list_issues(root))
    matching = path.with_name("same-trip.xlsx")
    workbook(matching, voyage="01S")
    p.process_tdr_files([matching])
    assert not any(row["id"].startswith("pending:") for row in list_issues(root))


def test_moved_failed_revision_is_not_hidden_by_older_active_report(tmp_path, monkeypatch):
    from tests.test_report_versions import revision

    path, root, p = data(tmp_path, monkeypatch)
    initial = revision(path, 5, voyage="01S")
    assert p.process_tdr_files([initial])["processed_count"] == 1
    held = revision(path.with_name("revised.xlsx"), 6, voyage="01S")
    with closing(openpyxl.load_workbook(held)) as book:
        book.active["E6"] = None
        book.save(held)
    p.process_tdr_files([held])
    held.rename(tmp_path / "moved.xlsx")
    assert any(row["filename"] == held.name for row in list_issues(root))
    later = revision(path.with_name("accepted.xlsx"), 7, voyage="01S", depart=17)
    assert p.process_tdr_files([later])["processed_count"] == 1
    assert not any(row["id"].startswith("pending:") for row in list_issues(root))


def crane_rows(path, *rows):
    with closing(openpyxl.load_workbook(path)) as book:
        ws = book.active
        ws["B41"] = "CRANES PRODUCTIVITY"
        ws["J12"], ws["K12"], ws["K15"] = datetime(2026, 1, 1, 11), timedelta(hours=1), timedelta(hours=1)
        for column, label in zip("BCDEFK", ("QC No.", "Start", "End", "Gross working", "Delay times", "Total (Conts)")):
            ws[column + "42"] = label
        for n, (code, clock, boxes) in enumerate(rows, 44):
            ws[f"B{n}"], ws[f"K{n}"] = code, boxes
            if clock:
                ws[f"C{n}"], ws[f"D{n}"] = datetime(2026, 1, 1, 8), datetime(2026, 1, 1, 12)
        book.save(path)


@pytest.mark.parametrize("rows,listed", [
    ([("GS", True, 20)], False),
    ([("GS", True, 20), ("GW01", False, None)], False),  # An empty slot of the form.
    ([("GS", True, 20), ("GW01", False, 90)], True),  # A crane that worked, with its clock left out.
    ([("GW01", False, 90), ("GS", True, 20)], True),
    ([], True),
])
def test_call_with_hired_gs_only_needs_no_check(tmp_path, monkeypatch, rows, listed):
    from desktop_ui.main_view import card
    from utils.dashboard_calls import build_calls
    from utils.desktop_state import DesktopState
    from utils.report_versions import NO_QC, STATUS, history_warnings

    path, root, processor = data(tmp_path, monkeypatch)
    crane_rows(path, *rows)
    result = processor.process_tdr_files([path], confirm_review=lambda *_: True)
    assert result["processed_count"] == 1
    assert [i["scope"] for i in list_issues(root)] == ["QC"] * listed
    assert bool(history_warnings(root)) == listed
    assert card(DesktopState().finish(result))["kind"] == ("warn" if listed else "ok")
    status = pd.read_excel(root / SUMMARY)[STATUS].fillna("")[0]
    assert (NO_QC in status) == listed
    # Another import rewrites the table and must keep what is known of this call.
    other = tmp_path / "other.xlsx"
    workbook(other, voyage="09S")
    processor.process_tdr_files([other], confirm_review=lambda *_: True)
    table = pd.read_excel(root / SUMMARY).set_index("Filename")[STATUS].fillna("")
    assert (NO_QC in table[path.name]) == listed and NO_QC in table["other.xlsx"]
    frames = pd.read_csv(root / "data_csv/vessel_summary.csv")
    empty = pd.DataFrame(columns=["Filename"])
    calls = build_calls(root / DATABASE, frames, empty, empty, empty, history_warnings(root), [], lambda row: None)["calls"]
    call = next(c for c in calls if c["source"] == path.name)
    assert any(f["kind"] == "missing_qc" for f in call["flags"]) == listed
    assert listed or call["qcIssue"] == "gs"

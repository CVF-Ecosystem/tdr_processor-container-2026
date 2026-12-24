"""Cells corrected in the application survive deleting the results and importing the Excel files again."""
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
import re
import shutil
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

import openpyxl
import pandas as pd
import pytest

from report_processor import ReportProcessor
from tests.test_corrections import data
from utils.corrections import compare_revision, correction_history, edit_fields, list_issues, save_changes, undo_correction
from utils.output_store import DATABASE, digest
from utils.saved_edits import keep, load, location

FIX = {"J12": "01/01/2026 11:00"}


def summary(root):
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        return pd.read_sql_query("SELECT * FROM vessel_summary", conn)


def add(root, *paths, **options):
    return ReportProcessor(output_dir=root).process_tdr_files(list(paths), **options)


def later_copy(path, name, year=2030, **cells):
    """Another Excel of the voyage. Only the time saved inside the file tells which is newer."""
    copy = path.with_name(name)
    with closing(openpyxl.load_workbook(path)) as book:
        for cell, value in cells.items():
            book.active[cell] = value
        book.save(copy)
    with ZipFile(copy) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    parts["docProps/core.xml"] = re.sub(
        rb"(<dcterms:modified[^>]*>).*?(</dcterms:modified>)",
        lambda m: m[1] + f"{year}-03-03T08:00:00Z".encode() + m[2], parts["docProps/core.xml"])
    with ZipFile(copy, "w") as dest:
        for name, content in parts.items():
            dest.writestr(name, content)
    return copy


@pytest.fixture
def corrected(tmp_path, monkeypatch):
    path, root, processor = data(tmp_path, monkeypatch)
    processor.process_tdr_files([path])
    save_changes(root, next(i["id"] for i in list_issues(root) if i["scope"] == "Giờ ngưng"), FIX)
    assert summary(root)["Net Working (hrs)"][0] == 6
    return path, root


@pytest.mark.parametrize("workers,overwrite,name", [(1, False, None), (3, True, None), (1, False, "renamed.xlsx")])
def test_rebuilt_store_gets_the_corrections_back(corrected, workers, overwrite, name):
    path, root = corrected
    if name:
        path = path.rename(path.with_name(name))
    shutil.rmtree(root)
    result = add(root, path, max_workers=workers, overwrite=overwrite)
    assert result["processed_count"] == 1 and "Đã lấy lại các ô đã sửa" in result["message"]
    row = summary(root).iloc[0]
    assert row["Net Working (hrs)"] == 6 and row["TDR Revision"] == "Sửa tay · J12"
    (saved,) = correction_history(root)
    assert saved["active"] and "J12" in saved["reason"]
    # The next correction and the next deletion start from the same cells.
    assert add(root, path)["processed_count"] == 0
    uid = next(i["id"] for i in list_issues(root))
    save_changes(root, uid, {"J12": "01/01/2026 12:00"})
    shutil.rmtree(root)
    add(root, path)
    assert summary(root)["Net Working (hrs)"][0] == 5


def test_undone_correction_does_not_come_back(corrected):
    path, root = corrected
    undo_correction(root, correction_history(root)[0]["id"])
    assert load(root) == {}
    shutil.rmtree(root)
    add(root, path)
    assert summary(root)["Net Working (hrs)"].isna()[0] and not correction_history(root)


def test_excel_changed_since_is_read_as_it_is(corrected):
    path, root = corrected
    shutil.rmtree(root)
    changed = later_copy(path, path.name, J12=datetime(2026, 1, 1, 13), K12=timedelta(hours=3), K15=timedelta(hours=3))
    assert add(root, changed)["processed_count"] == 1
    assert summary(root)["Net Working (hrs)"][0] == 4


@pytest.mark.parametrize("together", [True, False])
def test_newer_excel_of_the_voyage_never_silently_replaces_a_saved_correction(corrected, together):
    path, root = corrected
    newer = later_copy(path, "newer.xlsx", G30="khác")
    shutil.rmtree(root)
    if together:
        add(root, newer, path)
        assert summary(root)["Net Working (hrs)"][0] == 6
    else:
        add(root, newer)
        add(root, path)
        assert digest(path) in load(root)
    (held,) = [i for i in list_issues(root) if i.get("conflict")]
    assert held["filename"] == ("newer.xlsx" if together else path.name)
    if not together:  # The held file opens with the cells corrected before.
        assert next(f["value"] for f in edit_fields(root, held["id"]) if f["cell"] == "J12").startswith("01/01/2026 11:00")


def test_wrong_value_brought_back_is_replaced_from_excel(corrected):
    path, root = corrected
    shutil.rmtree(root)
    add(root, path)
    fixed = later_copy(path, path.name, J12=datetime(2026, 1, 1, 12), K12=timedelta(hours=2), K15=timedelta(hours=2))
    assert not add(root, fixed)["processed_count"]
    held, = [i for i in list_issues(root) if i.get("conflict")]
    save_changes(root, held["id"], {}, replace_id=compare_revision(root, held["id"])["report_id"])
    assert summary(root)["Net Working (hrs)"].tolist() == [5]


def test_reloading_the_excel_never_drops_a_correction_without_asking(corrected):
    path, root = corrected
    same = add(root, later_copy(path, path.name, K44=120))
    assert not same["processed_count"] and "đã sửa trong ứng dụng" in same["skipped_details"][0]["reason"]
    assert summary(root)["Net Working (hrs)"].tolist() == [6]
    result = add(root, later_copy(path, path.name, year=2031, E3="09S"))
    (_, sha, question, options), = result["date_questions"]
    assert "ô đã sửa trong ứng dụng" in question and summary(root)["Voyage"].tolist() == ["01S"]
    assert add(root, path, approval=(path, sha, options[0][1]))["replaced_count"] == 1
    assert summary(root)["Voyage"].tolist() == ["09S"]
    undo_correction(root, correction_history(root)[0]["id"])
    assert summary(root)["Net Working (hrs)"].tolist() == [6]


def test_store_moved_without_the_kept_file_makes_it_again(corrected):
    path, root = corrected
    before = load(root)
    location(root).unlink()
    add(root, path)
    assert load(root) == before


def test_older_excel_of_the_voyage_is_archived_as_before(corrected):
    path, root = corrected
    older = later_copy(path, "older.xlsx", year=2020, G30="khác")
    shutil.rmtree(root)
    result = add(root, older, path)
    assert summary(root)["Net Working (hrs)"][0] == 6
    assert "Bản cũ hơn" in result["skipped_details"][0]["reason"]


def test_correction_of_a_report_not_imported_again_yet_is_kept(corrected):
    path, root = corrected
    before = load(root)
    other = later_copy(path, "other.xlsx", E3="09S")
    shutil.rmtree(root)
    add(root, other)
    assert load(root) == before


def test_damaged_or_locked_copy_never_blocks_the_import(corrected, monkeypatch):
    path, root = corrected
    location(root).write_text("{", encoding="utf8")
    shutil.rmtree(root)
    result = add(root, path)
    assert result["processed_count"] == 1
    assert location(root).name in result["review_error"] and result["review_error"] in result["message"]
    assert not add(root, path)["review_error"]
    assert [p.read_text(encoding="utf8") for p in root.parent.glob("*.hong-*")] == ["{"]

    def locked(*paths):
        raise PermissionError("locked")

    monkeypatch.setattr("utils.saved_edits.os", SimpleNamespace(replace=locked, fsync=os.fsync))
    issue = next(i["id"] for i in list_issues(root) if i["scope"] == "Giờ ngưng")
    assert "Đã cập nhật" in save_changes(root, issue, FIX)
    monkeypatch.undo()
    keep(root)
    assert list(load(root)) == [digest(path)]


def test_corrections_made_before_this_release_are_kept_at_the_next_import(corrected):
    path, root = corrected
    location(root).unlink()
    add(root, path)
    assert json.loads(location(root).read_text(encoding="utf8"))[digest(path)][0]["after"] == FIX

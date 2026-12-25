"""A store written beside the application by releases up to 73dc052."""

import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from main import App
from report_processor import ReportProcessor
from utils import old_store, output_store
from utils.desktop_state import DesktopState, Phase
from utils.output_store import DATABASE, TARGETS, check_history
from utils.sqlite_uri import sqlite_uri


@pytest.fixture
def folder(tmp_path):
    """The application folder of release 2c67dd9: its own files beside the EXE, outputs empty."""
    with zipfile.ZipFile(Path(__file__).parent / "fixtures" / "store_2c67dd9.zip") as archive:
        archive.extractall(tmp_path)
    for path in list((tmp_path / "outputs").iterdir()):
        path.rename(tmp_path / path.name)
    return tmp_path


def content(folder):
    return {p: (folder / p).read_bytes() for p in TARGETS if (folder / p).exists()}


def window(folder):
    app = SimpleNamespace(output_dir=folder, desktop_state=DesktopState(), _state_listener=Mock())
    app._publish = lambda state: App._publish(app, state)
    return app


def test_first_start_brings_in_the_old_store_once(folder):
    before, app = content(folder), window(folder)
    assert App._check_store(app)
    assert app.desktop_state.phase == Phase.READY and "Đã đưa 3 chuyến" in app.desktop_state.message
    assert content(folder) == before and len(check_history(folder / "outputs")[0]) == 3
    # The reports are recognised afterwards, so nothing is counted twice.
    proc = ReportProcessor(output_dir=folder / "outputs")
    files = sorted((folder / "in").glob("*.xlsx"))
    assert proc.process_tdr_files(files)["processed_count"] == 3
    assert proc.process_tdr_files(files)["processed_count"] == 0
    assert len(check_history(folder / "outputs")[0]) == 3
    new = content(folder / "outputs")
    again = window(folder)
    assert App._check_store(again) and "Đã đưa" not in again.desktop_state.message
    assert content(folder / "outputs") == new and content(folder) == before


def test_removed_outputs_never_fall_back_to_the_stale_store(folder):
    assert App._check_store(window(folder))
    for path in content(folder / "outputs"):
        (folder / "outputs" / path).unlink()
    app = window(folder)
    assert not App._check_store(app) and app.desktop_state.phase == Phase.MISSING_STORE


def test_existing_outputs_are_never_mixed_with_the_old_store(folder):
    ReportProcessor(output_dir=folder / "outputs").process_tdr_files([folder / "in" / "1 sach.xlsx"])
    before = content(folder / "outputs")
    assert old_store.adopt(folder, folder / "outputs") == ""
    assert content(folder / "outputs") == before


@pytest.mark.parametrize("damage", ["missing csv", "no database", "not a database"])
def test_incomplete_old_store_is_kept_and_explained(folder, damage):
    if damage == "missing csv":
        (folder / "data_csv" / "qc_productivity.csv").unlink()
    elif damage == "no database":
        (folder / DATABASE).unlink()
    else:
        (folder / DATABASE).write_bytes(b"damaged" * 500)
    before, app = content(folder), window(folder)
    assert App._check_store(app) and app.desktop_state.message == old_store.UNREADABLE
    assert content(folder) == before and not content(folder / "outputs")
    result = ReportProcessor(output_dir=folder / "outputs").process_tdr_files([folder / "in" / "1 sach.xlsx"])
    assert result["processed_count"] == 1


def test_interrupted_copy_starts_over(folder, monkeypatch):
    real, seen = output_store._replace, []

    def stop(src, dest):
        seen.append(dest)
        if len(seen) == 4:
            raise KeyboardInterrupt
        real(src, dest)

    monkeypatch.setattr(output_store, "_replace", stop)
    with pytest.raises(KeyboardInterrupt):
        old_store.adopt(folder, folder / "outputs")
    monkeypatch.setattr(output_store, "_replace", real)
    assert (folder / "outputs" / output_store.PENDING).exists()
    app = window(folder)
    assert App._check_store(app) and "Đã đưa 3 chuyến" in app.desktop_state.message
    assert len(check_history(folder / "outputs")[0]) == 3


def test_old_store_in_use_holds_imports_until_it_is_free(folder, monkeypatch):
    writer = sqlite3.connect(folder / DATABASE)
    writer.execute("BEGIN EXCLUSIVE")
    app = window(folder)
    try:
        assert not App._check_store(app) and app.desktop_state.phase == Phase.MISSING_STORE
        assert app.desktop_state.message == old_store.IN_USE
    finally:
        writer.rollback()
        writer.close()
    assert App._check_store(app) and app.desktop_state.phase == Phase.READY
    assert "Đã đưa 3 chuyến" in app.desktop_state.message


def notice(folder):
    app = window(folder)
    assert App._check_store(app)
    App._show_left_behind(app)
    return app.desktop_state.message


def test_calls_left_in_the_old_store_are_announced_until_imported(folder):
    proc = ReportProcessor(output_dir=folder / "outputs")
    files = sorted((folder / "in").glob("*.xlsx"))
    proc.process_tdr_files(files[:1])
    before = content(folder)
    assert notice(folder) == old_store.LEFT.format(2)
    assert notice(folder) == old_store.LEFT.format(2) and content(folder) == before
    proc.process_tdr_files(files)
    assert "chưa có trong kho" not in notice(folder)


def test_store_brought_in_or_renamed_later_is_not_announced(folder):
    assert "Đã đưa 3 chuyến" in notice(folder)
    assert "chưa có trong kho" not in notice(folder)
    with sqlite3.connect(folder / "outputs" / DATABASE) as conn:
        conn.execute("UPDATE vessel_summary SET Filename = 'renamed ' || Filename")
    conn.close()
    assert old_store.left_behind(folder, folder / "outputs") == ""
    (folder / DATABASE).write_bytes(b"damaged" * 500)
    assert old_store.left_behind(folder, folder / "outputs") == ""


@pytest.mark.parametrize("mode", ["WAL", "DELETE"])
def test_old_release_killed_while_writing_loses_nothing(folder, mode):
    """WAL: the last committed row sits in the log only. DELETE: a half-written change must not count."""
    script = """
import os, sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.execute("PRAGMA journal_mode=" + sys.argv[2])
conn.execute("PRAGMA cache_size=1")
conn.execute("CREATE TABLE note(a)")
conn.execute("INSERT INTO note VALUES(7)")
conn.commit()
if sys.argv[2] == "DELETE":
    conn.execute("DELETE FROM vessel_summary")
    conn.executemany("INSERT INTO note VALUES(?)", [("x" * 3000,)] * 50)
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", script, str(folder / DATABASE), mode], check=True)
    side = "-wal" if mode == "WAL" else "-journal"
    assert (folder / (DATABASE.name + side)).stat().st_size
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.suffix != ".db-shm"}
    app = window(folder)
    assert App._check_store(app)
    after = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.suffix != ".db-shm"}
    after.pop(".tdr-has-history", None)
    assert after == before
    if mode == "WAL":
        assert "Đã đưa 3 chuyến" in app.desktop_state.message
        with closing(sqlite3.connect(folder / "outputs" / DATABASE)) as conn:
            assert conn.execute("SELECT a FROM note").fetchall() == [(7,)]
    else:
        assert app.desktop_state.message == old_store.UNREADABLE and not content(folder / "outputs")


def test_database_address_on_a_network_share():
    share = SimpleNamespace(as_uri=lambda: "file://server/share/TDR%20m%E1%BB%9Bi/tdr_master.db")
    assert sqlite_uri(share, "?mode=ro") == "file:////server/share/TDR%20m%E1%BB%9Bi/tdr_master.db?mode=ro"
    local = Path(__file__).resolve()
    assert sqlite_uri(local) == local.as_uri()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows network paths")
def test_imports_work_from_a_network_path(folder):
    share = Path(f"//127.0.0.1/{folder.drive[0]}$") / folder.relative_to(folder.anchor)
    if not share.exists():
        pytest.skip("No administrative share on this machine")
    assert "Đã đưa 3 chuyến" in notice(share)
    files = sorted((share / "in").glob("*.xlsx"))
    proc = ReportProcessor(output_dir=share / "outputs")
    result = proc.process_tdr_files(files)
    assert result["processed_count"] == 3 and not result.get("export_failed")
    assert proc.process_tdr_files(files)["processed_count"] == 0


def test_new_folder_without_any_store(tmp_path):
    app = window(tmp_path)
    (tmp_path / "outputs").mkdir()
    assert App._check_store(app) and "Chưa có dữ liệu" in app.desktop_state.message
    assert not main.adopt(tmp_path, tmp_path / "outputs")


def test_copied_folder_lists_a_held_report_once_at_its_new_place(folder):
    from utils.corrections import list_issues
    old, new = folder / "in", folder / "new place"
    (old / "4 legacy.xls").write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(512))
    proc = ReportProcessor(output_dir=folder / "outputs")
    proc.process_tdr_files([old / "4 legacy.xls"])
    old.rename(new)
    assert [Path(row["path"]).parent for row in list_issues(folder / "outputs")] == [old]
    proc.process_tdr_files([new / "4 legacy.xls"])
    assert [Path(row["path"]).parent for row in list_issues(folder / "outputs")] == [new]
    # A second file that still exists keeps its own line.
    (new / "5 copy.xls").write_bytes((new / "4 legacy.xls").read_bytes())
    proc.process_tdr_files([new / "5 copy.xls"])
    assert len(list_issues(folder / "outputs")) == 2

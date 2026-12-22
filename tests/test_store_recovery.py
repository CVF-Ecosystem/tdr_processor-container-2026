"""Regression cases for publication recovery and SQLite sidecars."""

import errno
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import openpyxl
import pytest

from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils import output_store as store


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = ReportProcessor(output_dir=tmp_path / "out")
    files = [tmp_path / "first.xlsx", tmp_path / "second.xlsx"]
    for path in files:
        workbook(path, voyage=path.stem)
    # Editing workbook metadata changes its digest without changing parsed rows.
    with closing(openpyxl.load_workbook(files[1])) as book:
        book.properties.description = "Distinct TDR source"
        book.save(files[1])
    assert p.process_tdr_files(files[:1])["processed_count"] == 1
    return p, files


def _snapshot(root):
    return {str(path): store.digest(root / path) for path in store.TARGETS if (root / path).is_file()}


def test_replace_retries_short_sharing_lock(batch, monkeypatch):
    proc, files = batch
    replace = Path.replace
    delays = []

    def locked_once(src, dest):
        if dest == proc.output_dir / store.DATABASE and not delays:
            raise PermissionError(errno.EACCES, "sharing violation")
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", locked_once)
    monkeypatch.setattr(store.time, "sleep", delays.append)
    assert proc.process_tdr_files(files[1:])["processed_count"] == 1
    assert delays == [store.REPLACE_DELAYS[0]]
    assert store.check_history(proc.output_dir)[0] == {path.name for path in files}


def test_persistent_replace_lock_reports_busy_and_restores(batch, monkeypatch):
    proc, _ = batch
    root = proc.output_dir
    before = _snapshot(root)
    replace = Path.replace
    delays = []

    def locked(src, dest):
        if dest == root / store.DATABASE and "new" in src.parts:
            raise PermissionError(errno.EACCES, "sharing violation")
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", locked)
    monkeypatch.setattr(store.time, "sleep", delays.append)
    text = Path("data_csv/vessel_summary.csv")
    with store.output_lock(root), pytest.raises(store.OutputBusyError):
        with store.stage_outputs(root) as work:
            (work / text).write_bytes((work / text).read_bytes() + b"\r\n")
            with closing(sqlite3.connect(work / store.DATABASE)) as conn, conn:
                conn.execute("CREATE TABLE sample (note TEXT)")
    assert delays == list(store.REPLACE_DELAYS)
    assert _snapshot(root) == before
    assert not (root / store.PENDING).exists()


def test_preflight_sharing_lock_reports_busy_without_writing(batch, monkeypatch):
    proc, _ = batch
    root = proc.output_dir
    before = _snapshot(root)
    open_file = Path.open

    def locked(path, mode="r", *args, **kwargs):
        if path == root / store.SUMMARY and mode == "r+b":
            raise PermissionError(errno.EACCES, "sharing violation")
        return open_file(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked)
    with store.output_lock(root), pytest.raises(store.OutputBusyError):
        with store.stage_outputs(root):
            pytest.fail("A held report should prevent staging")
    assert _snapshot(root) == before
    assert not (root / store.PENDING).exists()


def test_interrupted_publication_recovers_without_a_new_batch(batch, monkeypatch):
    proc, files = batch
    root = proc.output_dir
    before = _snapshot(root)
    replace = Path.replace

    def interruption(src, dest):
        if dest == root / store.SUMMARY and "new" in src.parts:
            raise KeyboardInterrupt
        return replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interruption)
        with pytest.raises(KeyboardInterrupt):
            proc.process_tdr_files(files[1:])
    assert _snapshot(root) != before
    assert (root / store.PENDING).exists()
    store.recover_pending(root)
    assert not (root / store.PENDING).exists()
    assert _snapshot(root) == before
    store.recover_pending(root)
    assert _snapshot(root) == before


def test_failed_cleanup_does_not_change_committed_result(batch, monkeypatch, caplog):
    proc, files = batch
    rmtree = store.shutil.rmtree

    def held(path, *args, **kwargs):
        if Path(path).name.startswith((".tdr-done-", ".tdr-stage-")):
            raise PermissionError(errno.EACCES, "held by scanner")
        return rmtree(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store.shutil, "rmtree", held)
        result = proc.process_tdr_files(files[1:])
    assert result["processed_count"] == 1
    assert not (proc.output_dir / store.PENDING).exists()
    assert store.check_history(proc.output_dir)[0] == {path.name for path in files}
    assert sum("Không thể dọn thư mục tạm" in record.message for record in caplog.records) == 2


def _leave_wal(db, statement):
    code = """
import os
import sqlite3
import sys
conn = sqlite3.connect(sys.argv[1])
assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
conn.execute("PRAGMA wal_autocheckpoint=0")
conn.execute(sys.argv[2])
conn.commit()
os._exit(0)
"""
    subprocess.run([sys.executable, "-B", "-c", code, str(db), statement], check=True)


def test_stale_wal_recovers_only_on_write_and_preserves_committed_rows(batch):
    proc, files = batch
    root = proc.output_dir
    db = root / store.DATABASE
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE recovery_probe (value TEXT)")
    _leave_wal(db, "INSERT INTO recovery_probe VALUES ('only in WAL')")
    wal = db.with_name(db.name + "-wal")
    assert wal.stat().st_size > 0
    before = {path: store.digest(path) for path in root.glob("tdr_master.db*")}
    with pytest.raises(OSError):
        store.check_history(root)
    assert {path: store.digest(path) for path in root.glob("tdr_master.db*")} == before
    with store.output_lock(root):
        assert store.check_history(root)[0] == {files[0].name}
    assert not list(root.glob("tdr_master.db-*"))
    assert not (root / store.WAL_BACKUP).exists()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT value FROM recovery_probe").fetchall() == [("only in WAL",)]
    assert proc.process_tdr_files(files[1:])["processed_count"] == 1


def test_wal_recovery_refuses_active_writer(batch):
    proc, _ = batch
    root = proc.output_dir
    with closing(sqlite3.connect(root / store.DATABASE)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE unfinished (note TEXT)")
        assert (root / store.SQLITE_SIDECARS[0]).exists()
        with pytest.raises(store.OutputBusyError):
            with store.output_lock(root):
                pytest.fail("Active writer should prevent a second writer")
        assert not (root / store.WAL_BACKUP).exists()


def test_wal_recovery_retries_after_active_reader_closes(batch):
    proc, files = batch
    root = proc.output_dir
    db = root / store.DATABASE
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE recovery_probe (value TEXT)")
    _leave_wal(db, "INSERT INTO recovery_probe VALUES ('keep me')")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("BEGIN")
        assert conn.execute("SELECT value FROM recovery_probe").fetchone() == ("keep me",)
        with pytest.raises(store.OutputBusyError):
            with store.output_lock(root):
                pytest.fail("Active reader should prevent WAL recovery")
        assert not (root / store.WAL_BACKUP).exists()
    assert proc.process_tdr_files(files[1:])["processed_count"] == 1
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT value FROM recovery_probe").fetchall() == [("keep me",)]


def test_unsafe_wal_recovery_keeps_original_database_and_journal_copy(batch):
    proc, _ = batch
    root = proc.output_dir
    db = root / store.DATABASE
    _leave_wal(db, "INSERT INTO vessel_summary (Filename) VALUES ('no-published-report.xlsx')")
    wal = db.with_name(db.name + "-wal")
    before = {path.name: store.digest(path) for path in (db, wal)}
    with pytest.raises(OSError, match="chưa đủ"):
        with store.output_lock(root):
            pytest.fail("An inconsistent WAL must prevent publication")
    backup = root / store.WAL_BACKUP
    assert all(store.digest(backup / name) == sha256 for name, sha256 in before.items())
    assert (backup / (db.name + "-shm")).is_file()


def test_second_batch_through_linked_output_root(batch, tmp_path):
    proc, files = batch
    linked = tmp_path / "linked-output"
    if os.name == "nt":
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(linked), str(proc.output_dir)],
            check=True, capture_output=True,
        )
    else:
        linked.symlink_to(proc.output_dir, target_is_directory=True)
    try:
        assert store.check_history(linked)[0] == {files[0].name}
        assert ReportProcessor(output_dir=linked).process_tdr_files(files[1:])["processed_count"] == 1
        assert store.check_history(linked)[0] == {path.name for path in files}
    finally:
        if os.name == "nt":
            linked.rmdir()
        else:
            linked.unlink()


def test_previous_interrupted_sqlite_backup_does_not_block_wal_recovery(batch):
    proc, files = batch
    root = proc.output_dir
    backup = root / store.WAL_BACKUP
    backup.mkdir()
    preserved = backup / store.DATABASE
    preserved.write_bytes(b"previous snapshot")
    db = root / store.DATABASE
    _leave_wal(db, "CREATE TABLE recovered_after_restart (x INTEGER)")
    assert proc.process_tdr_files(files[1:])["processed_count"] == 1
    assert preserved.read_bytes() == b"previous snapshot"
    assert not list(root.glob(store.WAL_BACKUP + "-*"))
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM recovered_after_restart").fetchone() == (0,)


@pytest.mark.parametrize("divergent", [False, True])
def test_pending_with_reader_wal_before_db_swap(batch, monkeypatch, divergent):
    proc, files = batch
    root = proc.output_dir
    replace = Path.replace

    def stop(src, dest):
        if dest == root / store.DATABASE and "new" in src.parts:
            raise KeyboardInterrupt
        return replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", stop)
        with pytest.raises(KeyboardInterrupt):
            proc.process_tdr_files(files[1:])
    db = root / store.DATABASE
    _leave_wal(db, "CREATE TABLE extra(id)" if divergent else "SELECT * FROM vessel_summary")
    if divergent:
        before = _snapshot(root)
        with pytest.raises(store.OutputBusyError):
            store.recover_pending(root)
        assert _snapshot(root) == before and (root / store.PENDING).exists()
        return
    store.recover_pending(root)
    assert not (root / store.PENDING).exists()
    assert store.check_history(root)[0] == {files[0].name}
    assert proc.process_tdr_files(files[1:])["processed_count"] == 1
    assert proc.process_tdr_files(files[1:])["processed_count"] == 0

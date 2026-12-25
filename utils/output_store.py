"""Serialize writers, prepare a private report set and recover interrupted publication."""

from __future__ import annotations

import csv
import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

import openpyxl

import config
from utils.own_excel import filename_counts
from utils.sqlite_uri import sqlite_uri

# Workbook, worksheet and corresponding CSV/SQLite name.
REPORTS = (
    (config.VESSEL_MASTER_FILE, config.VESSEL_SUMMARY_SHEET, "vessel_summary"),
    (config.QC_MASTER_FILE, config.QC_PRODUCTIVITY_SHEET, "qc_productivity"),
    (config.QC_OPERATOR_MASTER_FILE, config.QC_OPERATOR_PRODUCTIVITY_SHEET, "qc_operator_productivity"),
    (config.DELAY_MASTER_FILE, config.DELAY_DETAILS_SHEET, "delay_details"),
    (config.CONTAINER_MASTER_LONG_FILE, config.CONTAINER_SUMMARY_LONG_SHEET, "container_details_long"),
    (config.CONTAINER_MASTER_WIDE_FILE, config.CONTAINER_SUMMARY_WIDE_SHEET, "container_details_wide"),
)
DATABASE = Path("tdr_master.db")
SUMMARY = Path("data_excel") / config.VESSEL_MASTER_FILE
TARGETS = {DATABASE}
for book, _, table in REPORTS:
    TARGETS.update((Path("data_excel") / book, Path("data_csv") / (table + ".csv")))

PENDING = ".tdr-pending"
WAL_BACKUP = ".tdr-sqlite-backup"
SQLITE_SIDECARS = tuple(Path(DATABASE.name + suffix) for suffix in ("-wal", "-shm", "-journal"))
REPLACE_DELAYS = (0.1, 0.25, 0.5, 1.0)
LOG = logging.getLogger(__name__)
INCOMPLETE = (
    "Bộ kết quả chưa đủ hoặc lệch dữ liệu. Không ghi đè. "
    "Hãy lấy lại toàn bộ thư mục outputs gồm Excel, CSV và tdr_master.db."
)


class OutputBusyError(OSError):
    """Another process is holding an output required for the operation."""


def _is_busy(exc):
    return (
        isinstance(exc, (PermissionError, BlockingIOError))
        or getattr(exc, "winerror", None) in {5, 32, 33}
        or exc.errno in {errno.EBUSY, errno.ETXTBSY}
    )


def _replace(src, dest):
    for delay in (*REPLACE_DELAYS, None):
        try:
            src.replace(dest)
            return
        except OSError as exc:
            if not _is_busy(exc):
                raise
            if delay is None:
                raise OutputBusyError(f"Không thể ghi {dest.name}. Đóng tệp rồi thử lại.") from exc
            time.sleep(delay)


def _cleanup(path):
    try:
        shutil.rmtree(path)
    except OSError:
        LOG.warning("Không thể dọn thư mục tạm %s", path, exc_info=True)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_paths(root):
    for path in (*TARGETS, *SQLITE_SIDECARS):
        target = root / path
        if target.is_symlink() or target.resolve() != target.absolute():
            raise OSError(f"Đường dẫn ngoài thư mục kết quả: {path}")


def _sidecars(root):
    return [path for path in SQLITE_SIDECARS if (root / path).exists()]


def _require_closed_database(root):
    if _sidecars(root):
        raise OutputBusyError("Đóng chương trình đang ghi tdr_master.db rồi thử lại. Không xóa nhật ký.")


def _recover_sqlite(root):
    sidecars = _sidecars(root)
    if not sidecars:
        return
    db = root / DATABASE
    backup = root / WAL_BACKUP
    if not db.is_file() or SQLITE_SIDECARS[-1] in sidecars or backup.is_symlink():
        raise OSError(INCOMPLETE)
    copied = False
    try:
        with closing(sqlite3.connect(sqlite_uri(db, "?mode=rw"), uri=True, timeout=0)) as conn:
            # Load the existing SQLite shared-memory index before switching lock mode.
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            # Exclusive locking persists across the rollback and checkpoint.
            conn.execute("PRAGMA locking_mode=EXCLUSIVE")
            conn.execute("BEGIN IMMEDIATE")
            # Capture the original files while other SQLite writers are excluded.
            if backup.exists():
                # An earlier interrupted recovery may own this snapshot. Never
                # overwrite or delete it, and never let it block another attempt.
                backup = Path(tempfile.mkdtemp(prefix=WAL_BACKUP + "-", dir=root))
            else:
                backup.mkdir()
            try:
                for path in (DATABASE, *sidecars):
                    shutil.copyfile(root / path, backup / path)
            except OSError:
                _cleanup(backup)
                raise
            copied = True
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise OSError(INCOMPLETE)
            _history_rows(root, conn)
            conn.rollback()
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise OutputBusyError("tdr_master.db đang được sử dụng. Hãy thử lại.")
            if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise OSError(INCOMPLETE)
        _require_closed_database(root)
        check_history(root)
    except sqlite3.Error as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            if copied:
                _cleanup(backup)
            raise OutputBusyError("tdr_master.db đang được sử dụng. Hãy thử lại.") from exc
        raise OSError(INCOMPLETE) from exc
    except OutputBusyError:
        # SQLite preserves committed pages on a busy checkpoint. A later call
        # can retry with the current database and its current sidecars.
        if copied:
            _cleanup(backup)
        raise
    except OSError as exc:
        if _is_busy(exc):
            raise OutputBusyError("tdr_master.db đang được sử dụng. Hãy thử lại.") from exc
        raise
    _cleanup(backup)


def _only_journal_header_changed(db, saved):
    # Opening a read-only consumer that requests WAL increments the SQLite
    # change counter, version-valid-for and library version in page one.
    with db.open("rb") as current, saved.open("rb") as original:
        a, b = current.read(100), original.read(100)
        if len(a) != 100 or len(b) != 100 or a[:18] != b[:18] or a[20:24] != b[20:24] or a[28:92] != b[28:92]:
            return False
        while True:
            chunk = current.read(1024 * 1024)
            if chunk != original.read(1024 * 1024):
                return False
            if not chunk:
                return True


def _recover_interrupted(root):
    # A reader can switch the old DB to WAL while a batch is being published.
    # When the main file is still the old one, keep it locked and in place.
    pending = root / PENDING
    db = root / DATABASE
    saved = pending / "old" / DATABASE
    if not _sidecars(root):
        # Even a clean reader exit can leave the WAL-mode header behind.
        if (not db.is_file() or not saved.is_file() or saved.resolve() != saved.absolute()
                or digest(db) == digest(saved) or not _only_journal_header_changed(db, saved)):
            return _restore(root)
    wal, _, journal = (root / path for path in SQLITE_SIDECARS)
    if journal.exists() or not db.is_file() or not saved.is_file() or saved.resolve() != saved.absolute():
        raise OutputBusyError(INCOMPLETE)
    if wal.exists() and wal.stat().st_size:
        raise OutputBusyError("Còn giao dịch SQLite cần đối chiếu. Giữ nguyên cả bộ kết quả.")
    if not _only_journal_header_changed(db, saved):
        raise OSError(INCOMPLETE)
    try:
        with closing(sqlite3.connect(sqlite_uri(db, "?mode=rw"), uri=True, timeout=0)) as conn:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            conn.execute("PRAGMA locking_mode=EXCLUSIVE")
            conn.execute("BEGIN IMMEDIATE")
            if (wal.exists() and wal.stat().st_size) or conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise OutputBusyError(INCOMPLETE)
            _restore(root, locked_old=True)
            conn.rollback()
    except sqlite3.Error as exc:
        raise OutputBusyError("Kho SQLite đang bận hoặc chưa đọc được. Giữ nguyên thư mục kết quả.") from exc


def _restore(root, *, locked_old=False):
    pending = root / PENDING
    if pending.is_symlink() or pending.resolve() != pending.absolute():
        raise OSError(INCOMPLETE)
    index = pending / "changes.json"
    if index.is_symlink():
        raise OSError(INCOMPLETE)
    try:
        manifest = json.loads(index.read_text(encoding="utf8"))
    except (UnicodeError, ValueError) as exc:
        raise OSError(INCOMPLETE) from exc
    # Never follow a path from a manifest outside the fixed output list.
    if not isinstance(manifest, dict) or not manifest or not manifest.keys() <= {p.as_posix() for p in TARGETS}:
        raise OSError(INCOMPLETE)
    if locked_old and DATABASE.as_posix() not in manifest:
        raise OSError(INCOMPLETE)
    changes = []
    for name, hashes in manifest.items():
        if not isinstance(hashes, list) or len(hashes) != 2:
            raise OSError(INCOMPLETE)
        before, after = hashes
        dest = root / name
        if locked_old and dest == root / DATABASE:
            saved = pending / "old" / DATABASE
            if digest(saved) != before or not _only_journal_header_changed(dest, saved):
                raise OSError(INCOMPLETE)
            continue
        current = digest(dest) if dest.exists() else None
        if current == before:
            continue
        if current != after:
            raise OSError(f"{name} đã thay đổi trong khi khôi phục. Giữ nguyên thư mục outputs.")
        if before is None:
            changes.append((dest, None))
        else:
            saved = pending / "old" / name
            if saved.resolve() != saved.absolute() or digest(saved) != before:
                raise OSError(INCOMPLETE)
            changes.append((dest, saved))
    for dest, saved in changes:
        if saved is None:
            dest.unlink()
        else:
            _replace(saved, dest)
    _finish(pending)


def _finish(pending):
    # Moving the journal out of the way commits the set, even if cleanup is interrupted.
    temp = Path(tempfile.mkdtemp(dir=pending.parent, prefix=".tdr-done-"))
    try:
        _replace(pending, temp / "finished")
    finally:
        _cleanup(temp)


@contextmanager
def _writer_lock(root):
    try:
        lock = (root / ".tdr.lock").open("a+b")
    except OSError as exc:
        if _is_busy(exc):
            raise OutputBusyError("Một lượt khác đang ghi kết quả. Hãy thử lại.") from exc
        raise
    with lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OutputBusyError("Một lượt khác đang ghi kết quả. Hãy thử lại.") from exc
        yield


def _has_pending(root):
    pending = root / PENDING
    return pending.exists() or pending.is_symlink()


def recover_pending(root):
    """Restore an interrupted publication if the output directory has one."""
    root = Path(root).resolve()
    if not _has_pending(root):
        return
    with _writer_lock(root):
        _check_paths(root)
        if _has_pending(root):
            _recover_interrupted(root)


@contextmanager
def output_lock(root):
    """Keep the read/merge/write sequence exclusive across processes and instances."""
    root = Path(root).resolve()
    with _writer_lock(root):
        _check_paths(root)
        if _has_pending(root):
            _recover_interrupted(root)
        _recover_sqlite(root)
        yield


def _excel_rows(path, sheet):
    with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as wb:
        ws = wb[sheet]
        try:
            return filename_counts(ws)
        except Exception:
            # Saved by Excel, edited or damaged. The full reader decides, as it always has.
            LOG.debug("Đọc đầy đủ %s", path)
        rows = ws.values
        column = next(rows).index("Filename")
        return Counter(row[column] for row in rows if row[column] is not None)


def check_history(root):
    """Check report membership, allowing legitimately absent empty reports."""
    root = Path(root).resolve()
    _check_paths(root)
    _require_closed_database(root)
    db = root / DATABASE
    if not db.exists():
        if any((root / path).exists() for path in TARGETS):
            raise OSError(INCOMPLETE)
        return set(), {}
    if not (root / SUMMARY).is_file():
        raise OSError(INCOMPLETE)
    # The writer publishes closed DB files. Reading legacy WAL-mode headers
    # must not create empty sidecars that would block the next save.
    uri = sqlite_uri(db.resolve(), "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        return _history_rows(root, conn)


def _history_rows(root, conn):
    if not (root / SUMMARY).is_file():
        raise OSError(INCOMPLETE)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "vessel_summary" not in tables:
        raise OSError(INCOMPLETE)
    names = {r[0] for r in conn.execute("SELECT Filename FROM vessel_summary")}
    if "delay_events" in tables and "delay_details" not in tables:
        if conn.execute("SELECT 1 FROM delay_events LIMIT 1").fetchone():
            raise OSError(INCOMPLETE)
    for book, sheet, table in REPORTS:
        xlsx = root / "data_excel" / book
        text = root / "data_csv" / (table + ".csv")
        if table not in tables:
            if xlsx.exists() or text.exists():
                raise OSError(INCOMPLETE)
            continue
        # Table names are constants in REPORTS, never derived from a workbook.
        expected = Counter(r[0] for r in conn.execute(f"SELECT Filename FROM {table}"))  # nosec B608
        if not expected.keys() <= names:
            raise OSError(INCOMPLETE)
        if table == "delay_details" and "delay_events" in tables:
            alias = Counter(r[0] for r in conn.execute("SELECT Filename FROM delay_events"))
            if alias != expected:
                raise OSError(INCOMPLETE)
        if not expected and not xlsx.exists() and not text.exists():
            continue
        if not xlsx.is_file() or not text.is_file():
            raise OSError(INCOMPLETE)
        with text.open(encoding="utf-8-sig", newline="") as stream:
            actual = Counter(row["Filename"] for row in csv.DictReader(stream))
        if actual != expected or _excel_rows(xlsx, sheet) != expected:
            raise OSError(f"{book}: {INCOMPLETE}")
    hashes = {}
    if "_tdr_sources" in tables:
        hashes = dict(conn.execute("SELECT filename, sha256 FROM _tdr_sources"))
        if not hashes.keys() <= names:
            raise OSError(INCOMPLETE)
    return names, hashes


def _preflight(root, paths):
    _check_paths(root)
    _require_closed_database(root)
    for path in paths:
        target = root / path
        if target.exists():
            try:
                # Windows denies write access while Excel holds a shared-read handle.
                with target.open("r+b"):
                    pass
            except OSError as exc:
                if _is_busy(exc):
                    raise OutputBusyError(f"Không thể ghi {path.name}. Đóng tệp rồi thử lại.") from exc
                raise


def _publish(root, stage, changes):
    pending = root / PENDING
    with (stage / "changes.json").open("x", encoding="utf8") as f:
        json.dump(changes, f)
        f.flush()
        os.fsync(f.fileno())
    _replace(stage, pending)
    try:
        for name in changes:
            _replace(pending / "new" / name, root / name)
        _finish(pending)
    except Exception:
        _check_paths(root)
        _require_closed_database(root)
        _restore(root)
        raise


@contextmanager
def stage_outputs(root):
    """Caller holds output_lock. No live file changes until validation passes."""
    root = Path(root).resolve()
    _preflight(root, TARGETS)
    temp = Path(tempfile.mkdtemp(dir=root, prefix=".tdr-stage-"))
    try:
        stage = temp / "batch"
        work = stage / "new"
        for folder in ("data_excel", "data_csv"):
            (work / folder).mkdir(parents=True)
        original = {}
        for path in TARGETS:
            target = root / path
            if target.is_file():
                original[path] = digest(target)
                shutil.copyfile(target, work / path)
        yield work
        check_history(work)
        _preflight(root, TARGETS)
        changes = {}
        # The legacy deduplication key (vessel workbook) is published last.
        for path in sorted(TARGETS, key=lambda p: (p == SUMMARY, p == DATABASE, str(p))):
            target = root / path
            before = original.get(path)
            if (digest(target) if target.exists() else None) != before:
                raise OSError(f"{path.name} vừa thay đổi. Thử lại với bộ dữ liệu mới.")
            if not (work / path).exists():
                if before is not None:
                    raise OSError(INCOMPLETE)
                continue
            after = digest(work / path)
            if before == after:
                continue
            if before is not None:
                old = stage / "old" / path
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, old)
                if digest(old) != before:
                    raise OSError(INCOMPLETE)
            changes[path.as_posix()] = (before, after)
        if changes:
            _publish(root, stage, changes)
    finally:
        _cleanup(temp)

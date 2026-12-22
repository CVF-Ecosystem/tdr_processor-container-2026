"""Serialize writers, prepare a private report set and recover interrupted publication."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

import openpyxl

import config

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
INCOMPLETE = (
    "Bộ kết quả chưa đủ hoặc lệch dữ liệu. Không ghi đè. "
    "Hãy lấy lại toàn bộ thư mục outputs gồm Excel, CSV và tdr_master.db."
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_paths(root):
    for path in TARGETS:
        target = root / path
        if target.is_symlink() or target.resolve() != target.absolute():
            raise OSError(f"Đường dẫn ngoài thư mục kết quả: {path}")
    for suffix in ("-wal", "-shm", "-journal"):
        if (root / (DATABASE.name + suffix)).exists():
            raise OSError("Đóng chương trình đang ghi tdr_master.db rồi thử lại. Không xóa nhật ký.")


def _restore(root):
    pending = root / PENDING
    if not pending.exists():
        return
    if pending.is_symlink() or pending.resolve() != pending.absolute():
        raise OSError(INCOMPLETE)
    manifest = json.loads((pending / "changes.json").read_text(encoding="utf8"))
    # Never follow a path from a manifest outside the fixed output list.
    if not manifest or not manifest.keys() <= {p.as_posix() for p in TARGETS}:
        raise OSError(INCOMPLETE)
    for name, (before, after) in manifest.items():
        dest = root / name
        current = digest(dest) if dest.exists() else None
        if current == before:
            continue
        if current != after:
            raise OSError(f"{name} đã thay đổi trong khi khôi phục. Giữ nguyên thư mục outputs.")
        if before is None:
            dest.unlink()
        else:
            saved = pending / "old" / name
            if saved.resolve() != saved.absolute() or digest(saved) != before:
                raise OSError(INCOMPLETE)
            saved.replace(dest)
    _finish(pending)


def _finish(pending):
    # Moving the journal out of the way commits the set, even if cleanup is interrupted.
    with tempfile.TemporaryDirectory(dir=pending.parent, prefix=".tdr-done-") as temp:
        pending.rename(Path(temp) / "finished")


@contextmanager
def output_lock(root):
    """Keep the read/merge/write sequence exclusive across processes and instances."""
    root = root.resolve()
    with (root / ".tdr.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError("Một lượt khác đang ghi kết quả. Hãy thử lại.") from exc
        _check_paths(root)
        _restore(root)
        yield


def _excel_rows(path, sheet):
    with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as wb:
        rows = wb[sheet].values
        column = next(rows).index("Filename")
        return Counter(row[column] for row in rows if row[column] is not None)


def check_history(root):
    """Check report membership, allowing legitimately absent empty reports."""
    db = root / DATABASE
    if not db.exists():
        if any((root / path).exists() for path in TARGETS):
            raise OSError(INCOMPLETE)
        return set(), {}
    if not (root / SUMMARY).is_file():
        raise OSError(INCOMPLETE)
    _check_paths(root)
    # The writer publishes closed DB files. Reading legacy WAL-mode headers
    # must not create empty sidecars that would block the next save.
    uri = db.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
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
            expected = Counter(r[0] for r in conn.execute(f"SELECT Filename FROM {table}"))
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
    for path in paths:
        target = root / path
        if target.exists():
            try:
                # Windows denies write access while Excel holds a shared-read handle.
                with target.open("r+b"):
                    pass
            except OSError as exc:
                raise OSError(f"Không thể ghi {path.name}. Đóng tệp rồi thử lại.") from exc


def _publish(root, stage, changes):
    pending = root / PENDING
    with (stage / "changes.json").open("x", encoding="utf8") as f:
        json.dump(changes, f)
        f.flush()
        os.fsync(f.fileno())
    stage.rename(pending)
    try:
        for name in changes:
            (pending / "new" / name).replace(root / name)
        _finish(pending)
    except Exception:
        _restore(root)
        raise


@contextmanager
def stage_outputs(root):
    """Caller holds output_lock. No live file changes until validation passes."""
    root = root.resolve()
    _preflight(root, TARGETS)
    with tempfile.TemporaryDirectory(dir=root, prefix=".tdr-stage-") as temp:
        stage = Path(temp) / "batch"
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

"""Bring in the store that earlier desktop releases wrote beside the application.

Releases up to 73dc052 saved data_excel, data_csv and tdr_master.db in the
application folder itself. Later ones read the outputs folder only.
"""

import logging
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from utils.output_store import (
    DATABASE, SUMMARY, TARGETS, OutputBusyError, check_history, output_lock, stage_outputs,
)
from utils.sqlite_uri import sqlite_uri

MOVED = ("Đã đưa {} chuyến của bản cũ vào thư mục outputs. Kết quả mới nằm trong đó. "
         "Các tệp cũ cạnh ứng dụng còn nguyên và không được cập nhật nữa.")
UNREADABLE = ("Kho của bản cũ cạnh ứng dụng chưa đưa vào được vì các tệp thiếu hoặc lệch nhau. "
              "Chọn lại các tệp Excel gốc để nhập. Kho cũ được giữ nguyên.")
IN_USE = ("Số liệu của bản cũ còn nguyên nhưng đang được chương trình khác mở. "
          "Đóng bản TDR cũ, Excel hoặc chương trình đang mở số liệu đó, rồi mở lại ứng dụng.")
LEFT = ("Kho của bản cũ cạnh ứng dụng còn {} chuyến chưa có trong kho đang dùng. "
        "Số liệu cũ còn nguyên. Chọn lại các tệp Excel gốc của những chuyến đó để nhập.")


class OldStoreInUse(OutputBusyError):
    """Another program holds the store beside the application."""


def adopt(folder, root):
    """Copy the old store into an empty outputs folder. Returns what to tell the user, or ''.

    The copy is checked and published as one set, so an interruption leaves
    outputs empty and the next start tries again. A busy file raises OSError.
    """
    folder, root = Path(folder), Path(root)
    if any((root / path).exists() for path in TARGETS):
        return ""
    if not any((folder / path).is_file() for path in (DATABASE, SUMMARY)):
        return ""
    if not (folder / DATABASE).is_file():
        return UNREADABLE
    for name in ("data_excel", "data_csv"):
        (root / name).mkdir(parents=True, exist_ok=True)
    try:
        with output_lock(root), stage_outputs(root) as work:
            for path in TARGETS - {DATABASE}:
                if (folder / path).is_file():
                    shutil.copyfile(folder / path, work / path)
            uri = sqlite_uri((folder / DATABASE).resolve(), "?mode=ro")
            with closing(sqlite3.connect(uri, uri=True, timeout=2)) as old:
                # backup() waits forever on a busy source, so take the read lock first.
                old.execute("BEGIN")
                old.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                with closing(sqlite3.connect(work / DATABASE)) as new:
                    old.backup(new)
                    new.execute("PRAGMA journal_mode=DELETE")
            count = len(check_history(work)[0])
    except (OutputBusyError, PermissionError) as exc:
        if getattr(exc, "winerror", None) in (32, 33):
            raise OldStoreInUse(IN_USE) from exc
        raise
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise OldStoreInUse(IN_USE) from exc
        logging.exception("Chưa đưa được kho của bản cũ vào outputs")
        return UNREADABLE
    return MOVED.format(count)


def _calls(database):
    with closing(sqlite3.connect(sqlite_uri(database.resolve(), "?mode=ro"), uri=True, timeout=1)) as conn:
        return conn.execute('SELECT Filename, "Vessel Name", Voyage FROM vessel_summary').fetchall()


def left_behind(folder, root):
    """Tell how many calls of the old store the one in use lacks, or ''.

    Happens when someone tried a new release, then kept working in the old one.
    A call corrected since keeps its file name or its voyage, so either one counts.
    """
    old, new = Path(folder) / DATABASE, Path(root) / DATABASE
    if not old.is_file() or not new.is_file():
        return ""
    try:
        kept = _calls(new)
        names = {row[0] for row in kept}
        voyages = {_voyage(row) for row in kept}
        missing = {row[0] for row in _calls(old) if row[0] not in names and _voyage(row) not in voyages}
    except sqlite3.Error as exc:
        logging.warning("Chưa so được với kho của bản cũ: %s", exc)
        return ""
    return LEFT.format(len(missing)) if missing else ""


def _voyage(row):
    return tuple(str(value).strip().upper() for value in row[1:])

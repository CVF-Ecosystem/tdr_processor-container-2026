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

MOVED = ("Đã đưa {} chuyến của bản cũ vào thư mục outputs. Kết quả mới nằm trong đó. "
         "Các tệp cũ cạnh ứng dụng còn nguyên và không được cập nhật nữa.")
UNREADABLE = ("Kho của bản cũ cạnh ứng dụng chưa đưa vào được vì các tệp thiếu hoặc lệch nhau. "
              "Chọn lại các tệp Excel gốc để nhập. Kho cũ được giữ nguyên.")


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
            uri = (folder / DATABASE).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=2)) as old:
                # backup() waits forever on a busy source, so take the read lock first.
                old.execute("BEGIN")
                old.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                with closing(sqlite3.connect(work / DATABASE)) as new:
                    old.backup(new)
                    new.execute("PRAGMA journal_mode=DELETE")
            count = len(check_history(work)[0])
    except (OutputBusyError, PermissionError):
        raise
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise OutputBusyError("Kho của bản cũ đang được chương trình khác dùng.") from exc
        logging.exception("Chưa đưa được kho của bản cũ vào outputs")
        return UNREADABLE
    return MOVED.format(count)

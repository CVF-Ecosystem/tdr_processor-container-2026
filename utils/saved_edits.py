"""Corrections made in the application, kept once more beside the results folder.

The results folder can be deleted and rebuilt from the Excel sources. The cells
typed by the user exist nowhere else, so they are kept by the source's digest.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from utils.sqlite_uri import sqlite_uri

DATABASE = "tdr_master.db"
LOG = logging.getLogger(__name__)
UNREAD = ("Không đọc được tệp {name} giữ các ô đã sửa. Kho đang dùng không bị ảnh hưởng. "
          "Nếu vừa nhập lại sau khi mất kho, kiểm tra lại các ô từng sửa.")


def location(root):
    root = Path(root)
    return root.parent / (root.name + ".ban-sua.json")


def load(root):
    """Edit trails by source digest."""
    path = location(root)
    if path.is_symlink():
        raise OSError("Đường dẫn bản sửa đã lưu không hợp lệ.")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, dict) or not all(
        isinstance(trail, list) and trail and all(isinstance(edit.get("after"), dict) for edit in trail)
        for trail in data.values()
    ):
        raise ValueError("Không đọc được bản sửa đã lưu.")
    return data


def _state(root):
    """Every source the store knows, and the trail of each corrected report in use."""
    database = Path(root) / DATABASE
    if not database.is_file():
        return set(), {}
    with closing(sqlite3.connect(sqlite_uri(database.resolve(), "?mode=ro&immutable=1"), uri=True)) as conn:
        tables = {name for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "_tdr_versions" not in tables:
            return set(), {}
        known = {sha for sha, in conn.execute("SELECT sha256 FROM _tdr_versions WHERE sha256 IS NOT NULL")}
        if "_tdr_edits" not in tables:
            return known, {}
        rows = conn.execute("""SELECT v.sha256, e.changes FROM _tdr_versions v JOIN _tdr_edits e
                               ON e.report_id=v.report_id WHERE v.active=1 AND v.sha256 IS NOT NULL""")
        return known, {sha: trail for sha, changes in rows if (trail := json.loads(changes))}


def waiting(root):
    """Corrections whose source is not in the store, so importing it again must bring them back."""
    try:
        known, _ = _state(root)
        return {sha: trail for sha, trail in load(root).items() if sha not in known}
    except (OSError, ValueError, AttributeError, sqlite3.Error):
        LOG.warning("Không đọc được bản sửa đã lưu ngoài kho kết quả.", exc_info=True)
        return {}


def keep(root):
    """Follow the store for every source it knows. Keep what a deleted store can no longer tell.

    Returns what to tell the user when the kept corrections cannot be read.
    """
    notice = ""
    try:
        known, live = _state(root)
        path = location(root)
        try:
            before = load(root)
        except (ValueError, AttributeError):
            # Damaged by hand or by the disk. Set it aside, never write over it.
            notice = UNREAD.format(name=path.name)
            os.replace(path, path.with_name(path.name + f".hong-{time.time_ns()}"))
            before = {}
        except OSError:
            notice = UNREAD.format(name=path.name)
            raise
        after = {**{sha: trail for sha, trail in before.items() if sha not in known}, **live}
        if after == before:
            return notice
        temp = path.with_name(path.name + ".tmp")
        with temp.open("w", encoding="utf8") as stream:
            json.dump(after, stream, ensure_ascii=False, indent=1)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except (OSError, ValueError, sqlite3.Error):
        # The correction itself is already published. The next save tries again.
        LOG.warning("Chưa lưu thêm được bản sửa ngoài kho kết quả.", exc_info=True)
    return notice

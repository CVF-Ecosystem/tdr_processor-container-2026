"""Discover stable Excel inputs in the Watch folder."""

import logging
import stat
import time
from pathlib import Path
from zipfile import is_zipfile

from utils.file_utils import is_file_locked


FileVersion = tuple[int, int, int, int]
WatchBatch = dict[Path, FileVersion]
EXPORT_RETRY_DELAYS = (2, 4, 8, 16, 30)


def file_version(path: Path) -> FileVersion | None:
    """Return a lightweight identity for a regular file."""
    try:
        info = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def is_report_file(path: Path) -> bool:
    return not path.name.startswith("~$") and path.suffix.lower() in (".xlsx", ".xls")


class Watcher:
    """Poll existing and incoming files with per-run version deduplication."""

    def __init__(self, path_to_watch, *, settle_seconds: float = 2.0) -> None:
        self.path = Path(path_to_watch)
        self.settle_seconds = settle_seconds
        self.folder_missing = False
        self.is_running = False
        self._observed: dict[Path, tuple[FileVersion, float]] = {}
        self._handled: WatchBatch = {}
        self._waiting_for_zip: WatchBatch = {}
        self._retry_on_restart: set[Path] = set()
        self._export_retries: dict[Path, tuple[FileVersion, int, float]] = {}

    def start(self) -> None:
        if self.is_running:
            return
        self.is_running = True
        self._observed.clear()
        self.defer(self._retry_on_restart)
        self._retry_on_restart.clear()
        self._waiting_for_zip.clear()

    def stop(self) -> None:
        self.is_running = False

    def ready_files(self) -> WatchBatch:
        if not self.is_running:
            return {}

        ready = {}
        seen = set()
        now = time.monotonic()
        try:
            entries = sorted(self.path.iterdir())
        except OSError as exc:
            if not self.folder_missing:
                logging.warning("[Watcher] Không thấy thư mục: %s", exc)
            self.folder_missing = True
            return {}
        if self.folder_missing:
            self.folder_missing = False
            logging.info("[Watcher] Đã nhận lại thư mục.")

        for path in entries:
            if not is_report_file(path):
                continue
            seen.add(path)
            version = file_version(path)
            if version is None:
                continue
            retry = self._export_retries.get(path)
            if retry is not None and retry[0] != version:
                self._export_retries.pop(path)
                retry = None
            if retry is not None:
                if now < retry[2]:
                    continue
            elif self._handled.get(path) == version:
                continue

            observed_version, since = self._observed.setdefault(path, (version, now))
            if observed_version != version:
                self._observed[path] = (version, now)
                continue
            if now - since < self.settle_seconds or is_file_locked(path):
                continue

            # A copy may pause for longer than the settling interval. XLSX
            # archives need their ZIP directory at the end before dispatch.
            if path.suffix.lower() == ".xlsx" and not is_zipfile(path):
                if self._waiting_for_zip.get(path) != version:
                    logging.warning("[Watcher] Waiting for a complete XLSX file: %s", path.name)
                    self._waiting_for_zip[path] = version
                # A stable but unreadable file gets one review entry. A change
                # starts a fresh settling window and is always eligible again.
                if now - since < 60:
                    continue
            else:
                self._waiting_for_zip.pop(path, None)
            if file_version(path) == version:
                ready[path] = version

        for path in (self._observed.keys() | self._export_retries.keys()) - seen:
            self._observed.pop(path, None)
            self._handled.pop(path, None)
            self._waiting_for_zip.pop(path, None)
            self._retry_on_restart.discard(path)
            self._export_retries.pop(path, None)
        return ready

    def incomplete(self, path, version):
        return self._waiting_for_zip.get(path) == version

    def mark_dispatched(self, batch: WatchBatch) -> None:
        self._handled.update(batch)
        self._retry_on_restart.difference_update(batch)

    def retry_on_restart(self, batch: WatchBatch) -> None:
        """Rearm an export failure when the operator restarts Watch."""
        self._retry_on_restart.update(batch)

    def retry_export(self, batch: WatchBatch) -> bool:
        """Schedule another attempt and report the failure only once per episode."""
        had_retries = bool(self._export_retries)
        now = time.monotonic()
        for path, version in batch.items():
            attempt = 1
            previous = self._export_retries.get(path)
            if previous is not None and previous[0] == version:
                attempt = min(previous[1] + 1, len(EXPORT_RETRY_DELAYS))
            self._export_retries[path] = (
                version, attempt, now + EXPORT_RETRY_DELAYS[attempt - 1]
            )
        return bool(batch) and not had_retries

    def finish_export_retry(self, batch: WatchBatch) -> None:
        """Clear retry state when an attempt succeeds or fails permanently."""
        for path in batch:
            self._export_retries.pop(path, None)

    def defer(self, paths: set[Path]) -> None:
        """Rescan transient input failures after a fresh settling period."""
        for path in paths:
            self._handled.pop(path, None)
            self._observed.pop(path, None)
            self._export_retries.pop(path, None)

"""Discover stable Excel inputs in the Watch folder."""

import logging
import stat
import time
from pathlib import Path
from zipfile import is_zipfile

from utils.file_utils import is_file_locked


FileVersion = tuple[int, int, int, int]
WatchBatch = dict[Path, FileVersion]


def file_version(path: Path) -> FileVersion | None:
    """Return a lightweight identity for a regular file."""
    try:
        info = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class Watcher:
    """Poll existing and incoming files with per-run version deduplication."""

    def __init__(self, path_to_watch, *, settle_seconds: float = 2.0) -> None:
        self.path = Path(path_to_watch)
        self.settle_seconds = settle_seconds
        self.is_running = False
        self._observed: dict[Path, tuple[FileVersion, float]] = {}
        self._handled: WatchBatch = {}
        self._waiting_for_zip: WatchBatch = {}
        self._retry_on_restart: set[Path] = set()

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
            logging.warning("[Watcher] Cannot scan %s: %s", self.path, exc)
            return {}

        for path in entries:
            if path.name.startswith("~$") or path.suffix.lower() not in (".xlsx", ".xls"):
                continue
            seen.add(path)
            version = file_version(path)
            if version is None or self._handled.get(path) == version:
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
                continue
            if file_version(path) == version:
                ready[path] = version

        for path in self._observed.keys() - seen:
            self._observed.pop(path)
            self._handled.pop(path, None)
            self._waiting_for_zip.pop(path, None)
            self._retry_on_restart.discard(path)
        return ready

    def mark_dispatched(self, batch: WatchBatch) -> None:
        self._handled.update(batch)
        self._retry_on_restart.difference_update(batch)

    def retry_on_restart(self, batch: WatchBatch) -> None:
        """Rearm an export failure when the operator restarts Watch."""
        self._retry_on_restart.update(batch)

    def defer(self, paths: set[Path]) -> None:
        """Rescan transient input failures after a fresh settling period."""
        for path in paths:
            self._handled.pop(path, None)
            self._observed.pop(path, None)

"""
Task scheduler using the schedule library with threading support.

Provides TaskScheduler class for scheduling and running tasks at specific times.
Uses daemon threading to run scheduled jobs without blocking the main application.
"""

import schedule
import re
import threading
import logging
from typing import Callable, Optional


def normalize_time(value: str) -> str:
    """Accept one or two hour digits, always persist a strict 24-hour time."""
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", value.strip()):
        raise ValueError("Giờ hẹn không hợp lệ. Nhập giờ từ 00:00 đến 23:59, ví dụ 08:00.")
    return value.strip().zfill(5)


class TaskScheduler:
    def __init__(self, job_func: Optional[Callable[[], None]] = None) -> None:
        self.job_func = job_func
        self.thread: Optional[threading.Thread] = None
        self.scheduled_time: Optional[str] = None
        self._jobs = schedule.Scheduler()
        self._stop = threading.Event()

    def set_schedule(self, time_str: str) -> None:
        value = normalize_time(time_str)
        jobs = schedule.Scheduler()
        if self.job_func:
            jobs.every().day.at(value).do(self.job_func)
        self._jobs = jobs
        self.scheduled_time = value
        logging.info("[Scheduler] Đã đặt lịch hằng ngày lúc %s.", value)

    def next_run(self):
        return self._jobs.next_run if self.is_running() else None

    def clear_schedule(self) -> None:
        self._jobs = schedule.Scheduler()
        self.scheduled_time = None

    def _run_pending(self, stop: threading.Event) -> None:
        while not stop.wait(1):
            try:
                self._jobs.run_pending()
            except Exception:
                logging.exception("[Scheduler] Không chạy được lượt hẹn.")

    def start(self) -> None:
        if not self.is_running():
            self._stop = threading.Event()
            self.thread = threading.Thread(target=self._run_pending, args=(self._stop,), daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def is_running(self) -> bool:
        return not self._stop.is_set() and self.thread is not None and self.thread.is_alive()

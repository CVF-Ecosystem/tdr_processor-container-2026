# main.py
import tkinter as tk
from typing import Optional
from tkinter import filedialog, messagebox
import logging
from pathlib import Path
from dataclasses import replace
import os
from datetime import datetime
import queue
import threading
import sqlite3
import tempfile
import json
import time
import shutil
import subprocess
import sys
import webbrowser

# Shortcuts may start a packaged app in an unrelated working directory.
if __name__ == "__main__" and getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).parent)

# --- Import các module của dự án ---
try:
    import ttkbootstrap as ttkb
    from ttkbootstrap.constants import *  # noqa: F403
except ImportError:
    # Fallback cho trường hợp không có ttkbootstrap
    import tkinter.ttk as ttkb

    PRIMARY, SECONDARY, SUCCESS, INFO, WARNING, DANGER, LIGHT, DARK, OUTLINE = (
        "primary",
        "secondary",
        "success",
        "info",
        "warning",
        "danger",
        "light",
        "dark",
        "outline",
    )

try:
    import config
    from utils.logger_setup import setup_logging, log_error_details, log_session_end  # noqa: F401
    from report_processor import ReportProcessor, include_rejections
    from utils import output_store
    from utils.old_store import OldStoreInUse, adopt, left_behind
    from utils.desktop_state import DesktopState, Phase
    from utils.report_versions import formula_notice, outdated_count
    from utils.file_utils import is_file_locked, setup_project_directories
    from utils.dashboard_process import DashboardProcess, DashboardStartupError
    from utils.watcher import Watcher, file_version, is_report_file
    from utils.scheduler import TaskScheduler, normalize_time
    from utils.email_notifier import send_notification_email, send_test_email
    from utils.input_validator import (
        validate_email,
        validate_excel_file,
        validate_file_path,
        validate_smtp_port,
    )
    from utils.credential_manager import (
        save_smtp_credentials,
        get_smtp_credentials,
        delete_smtp_credentials,
        has_stored_credentials,
    )
except ImportError as e:
    messagebox.showerror(
        "Lỗi Khởi Tạo Nghiêm Trọng",
        f"Không thể import các module cần thiết:\n{e}\n\nVui lòng kiểm tra cấu trúc thư mục và cài đặt.",
    )
    sys.exit()

# --- Load Environment Configuration (Phase 3.1D) ---
config.load_environment_config()

# --- S4-3: System Tray (pystray + Pillow) ---
try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont  # noqa: F401

    _PYSTRAY_AVAILABLE = True
except ImportError:
    _PYSTRAY_AVAILABLE = False

# --- S4-10: Drag & Drop (tkinterdnd2) ---
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # noqa: F401

    _TKDND_AVAILABLE = True
except ImportError:
    _TKDND_AVAILABLE = False

# --- S4-11: Windows Toast Notifications (plyer) ---
try:
    from plyer import notification as _plyer_notification

    _TOAST_AVAILABLE = True
except ImportError:
    _TOAST_AVAILABLE = False


def _send_toast(title: str, message: str, timeout: int = 5) -> None:
    """S4-11: Bắn Windows Toast notification; im lặng nếu plyer không có."""
    if not _TOAST_AVAILABLE:
        return
    try:
        _plyer_notification.notify(
            title=title,
            message=message,
            app_name="TDR Processor",
            timeout=timeout,
        )
    except Exception:
        pass


def _create_tray_icon_image() -> "Image.Image":
    """Tạo icon 64×64 dạng container đơn giản bằng PIL."""
    img = Image.new("RGB", (64, 64), color="#1e6ba8")
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 14, 56, 50], outline="#ffffff", width=3)
    draw.line([8, 32, 56, 32], fill="#ffffff", width=2)
    draw.line([26, 14, 26, 50], fill="#ffffff", width=2)
    draw.line([40, 14, 40, 50], fill="#ffffff", width=2)
    return img


# --- Các hằng số ---
SETTINGS_FILE = Path("app_settings.json")
REQUIRED_DIRS = ["data_input", "backup", "outputs", "templates"]


class TextHandler(logging.Handler):
    def __init__(self, text_queue):
        super().__init__()
        self.text_queue = text_queue

    def emit(self, record):
        msg = self.format(record)
        self.text_queue.put(msg)


class App(ttkb.Window):  # type: ignore[misc]
    def __init__(self):
        super().__init__(themename="litera")
        self._manual_retry = None
        self._retry_timer = None
        self._watch_retry = {}
        self._approval = None
        self._date_queue = []
        self.view = None
        self._tray_icon = None
        self.protocol(
            "WM_DELETE_WINDOW", self.on_closing
        )  # Sửa lỗi: Gọi đến hàm on_closing đã được định nghĩa

        self.output_dir = Path.cwd()
        self.desktop_state = DesktopState()
        self._state_listener = None
        self._mail_events = queue.Queue()
        self._mail_version = 0
        self._mail_test = False
        self.log_queue: queue.Queue = queue.Queue()
        self.processor_thread: Optional[threading.Thread] = None
        self.watcher: Optional[Watcher] = None
        self._watch_in_flight = False
        self.review_window = None
        self.review_generation = 0
        self.scheduler: Optional[TaskScheduler] = None
        self.settings_window: Optional[tk.Toplevel] = None

        if not setup_project_directories(Path.cwd(), REQUIRED_DIRS):
            self.destroy()
            return

        self.load_settings()
        self.create_widgets()
        self.setup_logging()
        if self._check_store():
            self._show_formula_notice()
            self._show_left_behind()
            self.after(150, self._load_review_count)
        self.after(100, self.process_log_queue)
        self.after(2000, self.check_watched_files)
        self.init_scheduler()
        if self.view:
            self.view.render(self.desktop_state)
            if self.auto_mode_var.get():
                self.toggle_auto_mode()
        self.after(500, self._start_system_tray)  # S4-3: System tray

    def bind_desktop_state(self, listener):
        """One renderer, called immediately and on subsequent changes on the Tk thread."""
        self._state_listener = listener
        if listener:
            listener(self.desktop_state)

    def _publish(self, state):
        self.desktop_state = state
        if self._state_listener:
            self._state_listener(state)
        else:
            style = {Phase.IMPORTED: SUCCESS, Phase.READY: SUCCESS, Phase.IMPORTING: INFO,
                     Phase.UNCHANGED: INFO}.get(state.phase, WARNING)
            self.status_label.config(text=state.message, bootstyle=style)

    def _check_store(self):
        # This marker is only a warning that a previous store must exist. It
        # never supplies a path or replaces the publisher's recovery protocol.
        root = self.output_dir / "outputs"
        marker = self.output_dir / ".tdr-has-history"
        try:
            output_store.recover_pending(root)
            moved = "" if marker.exists() else adopt(self.output_dir, root)
            if moved and self.desktop_state.phase in (Phase.READY, Phase.MISSING_STORE):
                self._publish(replace(self.desktop_state, phase=Phase.READY, message=moved))
            if (root / output_store.DATABASE).is_file():
                if not marker.exists():
                    marker.touch(exist_ok=False)
                if self.desktop_state.phase == Phase.MISSING_STORE:
                    self._publish(DesktopState(watching=self.desktop_state.watching))
                return True
            if not marker.exists():
                if self.desktop_state.phase == Phase.READY and not moved:
                    self._publish(replace(self.desktop_state, message=(
                        "Chưa có dữ liệu. Nếu đang nâng cấp, hãy chép nguyên thư mục outputs của bản cũ trước khi nhập."
                    )))
                return True
            message = ("Không thấy kho đã dùng. Tạm dừng nhập. Khôi phục nguyên thư mục outputs "
                       "của bản cũ cạnh ứng dụng, rồi mở lại ứng dụng.")
        except OldStoreInUse as exc:
            message = str(exc)
        except OSError:
            message = ("Chưa kiểm tra được kho kết quả. Kiểm tra quyền ghi và đóng tệp đang mở, "
                       "rồi mở lại ứng dụng.")
        if self.desktop_state.phase != Phase.MISSING_STORE or self.desktop_state.message != message:
            self._publish(replace(self.desktop_state, phase=Phase.MISSING_STORE, message=message))
        return False

    def _show_left_behind(self):
        message = left_behind(self.output_dir, self.output_dir / "outputs")
        if message and self.desktop_state.phase == Phase.READY:
            self._publish(replace(self.desktop_state, message=message))

    def load_settings(self):
        self.overwrite_var = tk.BooleanVar(value=False)
        self.auto_mode_var = tk.BooleanVar(value=False)
        # Đặt giá trị mặc định trước
        self.schedule_time_var = tk.StringVar(value="08:00")
        self.schedule_enabled_var = tk.BooleanVar(value=False)
        self.email_enabled_var = tk.BooleanVar(value=False)
        self.recipient_email_var = tk.StringVar(value="")
        self.smtp_server_var = tk.StringVar(value="smtp.gmail.com")
        self.smtp_port_var = tk.StringVar(value="587")
        # SMTP credentials are NOT stored in settings - use credential_manager
        self.smtp_user_var = tk.StringVar(value="")  # Session only, not saved
        self.smtp_pass_var = tk.StringVar(value="")  # Session only, not saved
        self._credentials_configured = has_stored_credentials()

        if SETTINGS_FILE.exists():
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    settings = json.load(f)
                    # Older versions saved their working directory, not a user-selected
                    # destination. A copied settings file must never redirect this install.

                    self.auto_mode_var.set(settings.get("watch_enabled") is True)
                    self.schedule_time_var.set(settings.get("schedule_time", "08:00"))
                    self.schedule_enabled_var.set(
                        settings.get("schedule_enabled", False)
                    )
                    self.email_enabled_var.set(settings.get("email_enabled", False))
                    self.recipient_email_var.set(settings.get("recipient_email", ""))
                    self.smtp_server_var.set(
                        settings.get("smtp_server", "smtp.gmail.com")
                    )
                    self.smtp_port_var.set(settings.get("smtp_port", "587"))
                    # NOTE: smtp_user and smtp_pass are NOT loaded from file
                    # They are retrieved from secure storage (keyring/env vars) when needed
            except Exception as e:
                logging.error(f"Lỗi đọc file settings: {e}")

    def save_settings(self):
        # NOTE: SMTP credentials are NOT saved here - use credential_manager for secure storage
        settings = {
            "watch_enabled": getattr(self, "auto_mode_var", None).get() if hasattr(self, "auto_mode_var") else False,
            "schedule_time": self.schedule_time_var.get(),
            "schedule_enabled": self.schedule_enabled_var.get(),
            "email_enabled": self.email_enabled_var.get(),
            "recipient_email": self.recipient_email_var.get(),
            "smtp_server": self.smtp_server_var.get(),
            "smtp_port": self.smtp_port_var.get(),
            # smtp_user and smtp_pass are stored securely via credential_manager
        }
        # Replace only a complete file. Do not persist a draft merely by closing the app.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=SETTINGS_FILE.parent,
                                         prefix=".tdr-settings-", delete=False) as stream:
            tmp = Path(stream.name)
            try:
                json.dump(settings, stream, indent=4)
                stream.flush()
                os.fsync(stream.fileno())
            except Exception:
                stream.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp, SETTINGS_FILE)
        finally:
            tmp.unlink(missing_ok=True)

    def _set_schedule(self, enabled, value):
        if enabled:
            self.scheduler.set_schedule(value)
            self.scheduler.start()
        else:
            self.scheduler.stop()
            self.scheduler.clear_schedule()

    def init_scheduler(self):
        self.scheduler = TaskScheduler(job_func=self.run_scheduled_task)
        try:
            value = normalize_time(self.schedule_time_var.get())
            self.schedule_time_var.set(value)
            self._set_schedule(self.schedule_enabled_var.get(), value)
        except Exception as exc:
            self._set_schedule(False, None)
            self.schedule_enabled_var.set(False)
            self.schedule_time_var.set("08:00")
            logging.warning("[Scheduler] Tắt lịch không hợp lệ: %s", exc)
            self.after(0, lambda: messagebox.showwarning(
                "Đã tắt lịch hẹn", "Không đọc được giờ hẹn đã lưu. Mở Cài đặt để đặt lại giờ và bật lịch.",
                parent=self,
            ))

    def run_scheduled_task(self):
        # schedule runs on a worker. Access Tk and queue the job only on the UI thread.
        self.after(0, self._dispatch_schedule)

    def _dispatch_schedule(self):
        if getattr(self, "_scheduled_retry", None):
            return
        if (self._manual_retry or (self.processor_thread and self.processor_thread.is_alive())
                or self._watch_in_flight or (self.review_window and self.review_window.saving)):
            def retry():
                self._scheduled_retry = None
                self._dispatch_schedule()
            self._scheduled_retry = self.after(1000, retry)
            return
        try:
            files = sorted(p for p in Path("data_input").iterdir() if is_report_file(p) and p.is_file())
        except OSError:
            self._publish(replace(self.desktop_state, phase=Phase.MISSING_FOLDER, folder_missing=True,
                                  message="Không thấy thư mục data_input. Kiểm tra lại thư mục."))
            return
        if files:
            self.desktop_state = replace(self.desktop_state, folder_missing=False)
            self.start_processing(input_files=files, from_scheduler=True)
        else:
            self._publish(replace(self.desktop_state.begin("schedule"), phase=Phase.UNCHANGED,
                                  folder_missing=False, message="Không có báo cáo mới."))

    def setup_logging(self):
        setup_logging()
        text_handler = TextHandler(self.log_queue)
        formatter = logging.Formatter(
            "%(asctime)s - %(levelname)s: %(message)s", datefmt="%H:%M:%S"
        )
        text_handler.setFormatter(formatter)
        text_handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(text_handler)
        logging.info(f"Ứng dụng {config.APP_TITLE} đã khởi động.")

    def process_log_queue(self):
        while not self._mail_events.empty():
            version, ok = self._mail_events.get_nowait()
            if version == self._mail_version and not ok:
                note = "Không gửi được thư. Kiểm tra cài đặt email."
                self._publish(replace(self.desktop_state, mail_notice=note,
                                      message=self.desktop_state.message + " " + note))
        try:
            while True:
                msg = self.log_queue.get_nowait()
                if self._state_listener:
                    continue
                self.log_text_widget.config(state=tk.NORMAL)
                self.log_text_widget.insert(tk.END, msg + "\n")
                self.log_text_widget.see(tk.END)
                self.log_text_widget.config(state=tk.DISABLED)
        except queue.Empty:
            pass
        finally:
            self.after(100, self.process_log_queue)

    def create_widgets(self):
        from desktop_ui import mount
        from desktop_ui.theme import apply_identity
        from desktop_ui.history import History

        apply_identity(self)
        scale = self.winfo_fpixels("1i") / 96
        self.geometry(f"{round(820 * scale)}x{round(600 * scale)}")
        self.minsize(round(760 * scale), round(460 * scale))
        self.history = History(self.output_dir / "outputs")
        actions = dict(
            start_processing=self.start_processing, open_review=self.open_review,
            open_web_dashboard=self.open_web_dashboard, open_settings=self.open_settings_window,
            toggle_watch=self._toggle_watch, set_overwrite=self.overwrite_var.set,
            open_output_folder=self.open_output_folder, open_result_excel=self.open_result_excel,
            open_powerbi=self.open_powerbi_report, cancel_retry=self.cancel_retry,
            history=self.history.recent, open_history=lambda: self.history.show(self),
            next_run=lambda: self.scheduler.next_run() if self.scheduler else None,
        )
        self.view = mount(self, actions)
        self.bind_desktop_state(self.view.render)

    def open_result_excel(self):
        root = self.output_dir / "outputs"
        try:
            output_store.recover_pending(root)
            book = root / output_store.SUMMARY
            if not book.is_file():
                self._dashboard_notice("Chưa có Excel kết quả. Hãy nhập báo cáo trước.")
                return
            os.startfile(book)
        except OSError:
            self._dashboard_notice("Chưa mở được Excel. Kiểm tra thư mục kết quả và ứng dụng Excel.")

    def _toggle_watch(self, enabled):
        self.auto_mode_var.set(enabled)
        self.toggle_auto_mode()
        try:
            self.save_settings()
        except OSError:
            self._dashboard_notice("Không lưu được lựa chọn tự nhận cho lần mở sau.")

    def cancel_retry(self):
        if self._retry_timer:
            self.after_cancel(self._retry_timer)
            self._retry_timer = None
        self._manual_retry = None
        self._date_queue = []
        if self.watcher and self._watch_retry:
            self.watcher.finish_export_retry(self._watch_retry)
            self._watch_retry = {}
        self._publish(DesktopState(watching=self.desktop_state.watching,
                                   review_total=self.desktop_state.review_total,
                                   message="Đã bỏ lượt chờ. Kết quả cũ được giữ nguyên."))

    def _retry_pending(self):
        self._retry_timer = None
        if not self._manual_retry:
            return
        files, versions, store, source = self._manual_retry
        if (self.processor_thread and self.processor_thread.is_alive()) or (self.review_window and self.review_window.saving):
            self._retry_timer = self.after(2000, self._retry_pending)
            return
        if (store != file_version(self.output_dir / "outputs" / output_store.DATABASE)
                or versions != [file_version(f) for f in files]):
            self._manual_retry = None
            self._publish(replace(self.desktop_state, phase=Phase.ERROR, retrying=False,
                                  message="Tệp hoặc kho đã thay đổi. Kiểm tra rồi chọn lại báo cáo."))
            return
        self.start_processing(files, from_scheduler=source == "schedule", retry=True)

    def toggle_auto_mode(self):
        if self.auto_mode_var.get():
            input_path = Path("data_input")
            if not self.watcher:
                self.watcher = Watcher(input_path)
            self.watcher.start()
            self._publish(replace(self.desktop_state, watching=True,
                                  message="Đang tự nhận báo cáo từ data_input."))
        else:
            if self.watcher:
                self.watcher.stop()
            self._publish(replace(self.desktop_state, watching=False, folder_missing=False,
                                  phase=Phase.READY, message="Đã tắt tự nhận."))

    def check_watched_files(self):
        try:
            busy = self.processor_thread and self.processor_thread.is_alive()
            review = getattr(self, "review_window", None)
            if self.watcher and not getattr(self, "_manual_retry", None) and not busy and not self._watch_in_flight and not (review and review.saving):
                batch = self.watcher.ready_files()
                if (self.watcher.is_running and isinstance(getattr(self, "desktop_state", None), DesktopState)
                        and self.watcher.folder_missing != self.desktop_state.folder_missing):
                    missing = self.watcher.folder_missing
                    self._publish(replace(self.desktop_state, folder_missing=missing,
                                          phase=Phase.MISSING_FOLDER if missing else Phase.READY,
                                          message="Không thấy thư mục, sẽ tự nhận lại khi có." if missing
                                          else "Đã kết nối lại thư mục. Đang tự nhận báo cáo."))
                if batch and self.start_processing(input_files=list(batch), watched_batch=batch):
                    self.watcher.mark_dispatched(batch)
        finally:
            self.after(2000, self.check_watched_files)

    def open_powerbi_report(self):
        template_path = Path(getattr(sys, "_MEIPASS", self.output_dir)) / "tdr_dashboard.pbix"
        output_dir = self.output_dir / "outputs"

        if not template_path.exists():
            messagebox.showerror(
                "Lỗi",
                f"Không tìm thấy file Power BI tại:\n{template_path.resolve()}",
            )
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_name = f"TDR_Dashboard_{timestamp}.pbix"
        new_report_path = output_dir / report_name

        try:
            shutil.copy(template_path, new_report_path)
            logging.info(f"Đã tạo file báo cáo mới: {new_report_path}")
            messagebox.showinfo(
                "Mở Power BI",
                "Một file báo cáo Power BI mới đã được tạo.\n\n"
                "Nếu Power BI hỏi hoặc cần refresh dữ liệu, "
                "vui lòng trỏ nguồn đến thư mục CSV sau:\n\n"
                f"{output_dir / 'data_csv'}",
                parent=self,
            )
            # Cross-platform file opening
            if os.name == "nt":
                os.startfile(new_report_path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(new_report_path)])
            else:
                subprocess.Popen(["xdg-open", str(new_report_path)])
        except Exception as e:
            logging.error(f"Lỗi khi xử lý file Power BI: {e}", exc_info=True)
            messagebox.showerror(
                "Lỗi", f"Không thể tạo hoặc mở file báo cáo Power BI.\nLỗi: {e}"
            )

    def _dashboard_notice(self, text):
        if self._state_listener:
            self._publish(replace(self.desktop_state, dashboard_notice=text))
        else:
            self.status_label.config(text=text)

    def open_web_dashboard(self):
        if getattr(self, "_dashboard_poll", None) is not None:
            return

        try:
            output_store.recover_pending(self.output_dir / "outputs")
        except OSError as error:
            logging.warning("[Dashboard] Chưa khôi phục được kết quả: %s", error)
            messagebox.showerror(
                "Chưa khôi phục được kết quả",
                f"{error}\n\nXử lý lỗi rồi mở lại Web Dashboard.",
            )
            return

        if getattr(self, "_dashboard", None) is None:
            self._dashboard = DashboardProcess(self.output_dir)
            self.bind("<Destroy>", self._stop_web_dashboard, add="+")
        try:
            self._dashboard.start()
        except (DashboardStartupError, OSError) as error:
            self._dashboard_error(error)
            return
        self._dashboard_notice("Đang mở Web Dashboard…")
        self._dashboard_poll = self.after(0, self._check_dashboard_ready)

    def _check_dashboard_ready(self):
        self._dashboard_poll = None
        try:
            if not self._dashboard.ready():
                self._dashboard_poll = self.after(150, self._check_dashboard_ready)
                return
        except DashboardStartupError as error:
            self._dashboard_error(error)
            return

        self._dashboard_notice("Web Dashboard đang chạy.")
        threading.Thread(
            target=webbrowser.open, args=(self._dashboard.url,), daemon=True
        ).start()

    def _dashboard_error(self, error):
        self._dashboard.stop()
        logging.warning("[Dashboard] %s", error)
        self._dashboard_notice("Chưa mở được Web Dashboard.")
        messagebox.showerror(
            "Không mở được Web Dashboard",
            f"{error}\n\nThử mở lại Web Dashboard.",
        )

    def _stop_web_dashboard(self, event=None):
        if event is not None and event.widget is not self:
            return
        poll = getattr(self, "_dashboard_poll", None)
        if poll is not None:
            self.after_cancel(poll)
            self._dashboard_poll = None
        dashboard = getattr(self, "_dashboard", None)
        if dashboard is not None:
            dashboard.stop()

    def open_settings_window(self):
        from desktop_ui.settings_view import FIELDS, open_settings

        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        values = {key: getattr(self, key + "_var") for key in FIELDS}
        self._settings_snapshot = {key: var.get() for key, var in values.items()}

        def cancel():
            for key, var in values.items():
                var.set(self._settings_snapshot[key])

        self.settings_box = open_settings(self, values, dict(
            save=self.apply_settings, cancel=cancel, test_mail=self._send_test_mail,
            clear_credentials=self._clear_smtp_credentials,
        ), credentials_saved=self._credentials_configured)
        self.settings_window = self.settings_box.window
        self.settings_window.grab_set()

    def _send_test_mail(self):
        """Send one message with what the form shows, or with the stored account when it is blank."""
        if self._mail_test:
            self.settings_box.show_note("Đang gửi thư thử…")
            return
        box, results = self.settings_box, queue.Queue()
        user, password = self.smtp_user_var.get().strip(), self.smtp_pass_var.get()
        form = (self.smtp_server_var.get().strip(), self.smtp_port_var.get().strip())
        recipient = self.recipient_email_var.get().strip()

        def send():
            try:
                account = (user, password) if user or password else get_smtp_credentials() or ("", "")
                results.put(send_test_email(*form, *account, recipient))
            except Exception as exc:
                logging.warning("[Email] Không gửi được thư thử: %s", type(exc).__name__)
                results.put((False, "Chưa gửi được thư thử. Kiểm tra lại các ô rồi thử lại."))

        def check():
            if results.empty():
                self.after(150, check)
                return
            self._mail_test = False
            sent, text = results.get_nowait()
            if box.window.winfo_exists():
                box.show_note(text, good=True) if sent else box.show_error(text)

        self._mail_test = True
        box.show_note("Đang gửi thư thử…")
        threading.Thread(target=send, daemon=True).start()
        self.after(150, check)

    def _clear_smtp_credentials(self):
        if messagebox.askyesno("Xóa tài khoản gửi thư", "Xóa tài khoản đã lưu trên máy này?",
                               parent=self.settings_window, default=messagebox.NO):
            if not delete_smtp_credentials():
                self.settings_box.show_error("Chưa xóa được tài khoản.")
                return
            self._credentials_configured = False
            self.smtp_user_var.set("")
            self.smtp_pass_var.set("")
            self._settings_snapshot.update(smtp_user="", smtp_pass="")
            self.settings_box.show_note("Đã xóa tài khoản.", good=True)

    def apply_settings(self):
        try:
            schedule_enabled = self.schedule_enabled_var.get()
            schedule_time = self.schedule_time_var.get()
            email_enabled = self.email_enabled_var.get()
            recipient_email = self.recipient_email_var.get().strip()
            smtp_port_str = self.smtp_port_var.get().strip()

            try:
                schedule_time = normalize_time(schedule_time)
            except ValueError:
                if schedule_enabled:
                    raise
                schedule_time = "08:00"

            if email_enabled:
                # Use unified validator from input_validator module
                try:
                    smtp_port_int = int(smtp_port_str)
                except (ValueError, TypeError):
                    raise ValueError("Cổng SMTP phải là số.")
                if not validate_smtp_port(smtp_port_int)[0]:
                    raise ValueError("Cổng SMTP chưa đúng. Thường là 587 hoặc 465.")

                if not validate_email(recipient_email)[0]:
                    raise ValueError("Địa chỉ nhận thư chưa đúng. Ví dụ ten@congty.com.")

                # Check for credentials in secure storage or session
                creds = get_smtp_credentials()
                has_session_creds = (
                    self.smtp_user_var.get() and self.smtp_pass_var.get()
                )
                if not creds and not has_session_creds:
                    raise ValueError(
                        "Hãy nhập tài khoản và mật khẩu gửi thư."
                    )

            password = self.smtp_pass_var.get()
            user = self.smtp_user_var.get().strip()
            if bool(user) != bool(password):
                raise ValueError("Điền đủ tài khoản và mật khẩu gửi thư.")
        except ValueError as e:
            self.settings_box.show_error(str(e))
            return

        previous = self.scheduler.scheduled_time
        try:
            self._set_schedule(schedule_enabled, schedule_time)
            self.schedule_time_var.set(schedule_time)
            if password:
                if not save_smtp_credentials(user, password):
                    raise ValueError("Không lưu được tài khoản gửi thư.")
                self._credentials_configured = True
                self.smtp_pass_var.set("")
                self.smtp_user_var.set("")
            self.save_settings()
        except Exception as exc:
            self._set_schedule(previous is not None, previous)
            logging.warning("[Settings] Không lưu được cài đặt: %s", exc)
            self.settings_box.show_error(str(exc) if isinstance(exc, ValueError) else
                                         "Chưa ghi được cài đặt. Lịch cũ được giữ nguyên.")
            return
        if getattr(self, "_scheduled_retry", None) and (not schedule_enabled or previous != schedule_time):
            self.after_cancel(self._scheduled_retry)
            self._scheduled_retry = None
        if self._state_listener:
            self._publish(replace(self.desktop_state, settings_notice="Đã lưu cài đặt."))
        else:
            self.status_label.config(text="Đã lưu cài đặt.", bootstyle=SUCCESS)
        if self.settings_window is not None:
            self.settings_box.close()

    def start_processing(self, input_files=None, from_scheduler=False, *, watched_batch=None, retry=False, approval=None):
        review = getattr(self, "review_window", None)
        if review and review.saving:
            if from_scheduler:
                self.after(2000, lambda: self.start_processing(input_files, from_scheduler=True))
            elif watched_batch is None:
                messagebox.showinfo("Đang lưu", "Đợi lưu xong rồi nhập báo cáo.", parent=self)
            return
        if self.processor_thread and self.processor_thread.is_alive():
            messagebox.showwarning(
                "Đang nhập báo cáo", "Đợi lần nhập này xong rồi nhập tiếp."
            )
            return

        files_to_process = []
        if from_scheduler:
            files_to_process = input_files
        elif input_files:  # Từ watcher
            files_to_process = input_files
        else:  # Từ nút bấm
            files = filedialog.askopenfilenames(
                title="Select TDR files (.xlsx, .xls)",
                filetypes=[("Excel files", "*.xlsx *.xls")],
            )
            if not files:
                logging.info("User selected no files.")
                return
            files_to_process = [Path(f) for f in files]

        if not files_to_process:
            logging.warning("No files selected or found to process.")
            return

        if isinstance(getattr(self, "desktop_state", None), DesktopState):
            if not self._check_store():
                return
            if self._manual_retry and not retry:
                self._dashboard_notice("Hãy đóng Excel hoặc bỏ lượt đang chờ trước khi nhập tiếp.")
                return
            self.view.clear_ask()
            if not retry:
                self._approval = approval
                if not approval:
                    self._date_queue = []
            self._pending_batch = (files_to_process, [file_version(f) for f in files_to_process],
                                   file_version(self.output_dir / "outputs" / output_store.DATABASE),
                                   "schedule" if from_scheduler else "manual")
            self._mail_version += 1
            source = "watch" if watched_batch is not None else "schedule" if from_scheduler else "manual"
            self._publish(self.desktop_state.begin(source))
        self.set_gui_state(processing=True)
        overwrite = self.overwrite_var.get() if watched_batch is None and not retry and not from_scheduler else False
        self.processor_thread = threading.Thread(
            target=self.processing_worker,
            args=(files_to_process, self.output_dir, overwrite),
            kwargs={"watched_batch": watched_batch} if watched_batch is not None else {"interactive": not from_scheduler},
            daemon=True,
        )
        self.processor_thread.start()
        if watched_batch is not None:
            self._watch_in_flight = True
        return True

    def _ask_dates(self, pending):
        if not pending or self.view._after_import:
            return
        path, sha, reason, *choices = pending[0]
        def accept(*choice):
            self._date_queue = pending[1:]
            self.start_processing([path], approval=(path, sha, *choice))
        if choices:
            def later():
                self._ask_dates(pending[1:])
            options = [(label, lambda choice=choice: accept(choice), "plain") for label, choice in choices[0]]
            self.view.ask(f"{path.name} · {reason}", [*options, ("Để sau", later, "plain")])
            return
        self.view.ask(f"{path.name} · {reason}", [
            ("Mở Cần kiểm tra", self.open_review, "main"),
            ("Xác nhận và nhập", accept, "plain"),
        ])

    def processing_worker(self, file_paths, output_dir, overwrite, *, watched_batch=None, interactive=False):
        start_total_time = time.perf_counter()
        deferred = set()

        def complete(result=None, watch_failed=False):
            try:
                if watched_batch is not None and self.watcher:
                    self.watcher.defer(deferred)
                    if (
                        result
                        and result.get("export_failed")
                        and result.get("retryable_export") is True
                    ):
                        retry_batch = {
                            path: watched_batch[path]
                            for path in valid_files
                            if path not in deferred
                        }
                        self._watch_retry = retry_batch
                        if self.watcher.retry_export(retry_batch):
                            logging.warning(
                                "[Watch] Lưu kết quả tạm thời thất bại. Sẽ tự thử lại. %s",
                                result.get("message", ""),
                            )
                        self.set_gui_state(processing=False)
                        if isinstance(getattr(self, "desktop_state", None), DesktopState):
                            self._publish(self.desktop_state.finish(result, retrying=True))
                        return
                    self.watcher.finish_export_retry(watched_batch)
                    self._watch_retry = {}
                    if watch_failed or (result and result.get("export_failed")):
                        self.watcher.retry_on_restart(watched_batch)
                if result is None:
                    self.set_gui_state(processing=False)
                    if isinstance(getattr(self, "desktop_state", None), DesktopState):
                        self._publish(replace(self.desktop_state, phase=Phase.READY,
                                              message="Đang chờ tệp sẵn sàng."))
                else:
                    self.on_processing_complete(result)
            finally:
                if watched_batch is not None:
                    self._watch_in_flight = False

        try:
            valid_files = []
            rejected_inputs = {}

            for path in file_paths:
                if watched_batch is not None and (
                    file_version(path) != watched_batch[path] or is_file_locked(path)
                ):
                    deferred.add(path)
                    continue
                if path.name.startswith("~$"):
                    continue
                self.update_status(f"Kiểm tra {path.name}")
                try:
                    valid, reason = validate_file_path(str(path))
                    if valid:
                        valid, reason = validate_excel_file(str(path), max_size_mb=100)
                except (FileNotFoundError, PermissionError):
                    if watched_batch is not None:
                        deferred.add(path)
                        continue
                    valid, reason = False, "Không đọc được tệp. Kiểm tra vị trí và đóng Excel."
                if watched_batch is not None:
                    if file_version(path) != watched_batch[path] or is_file_locked(path):
                        deferred.add(path)
                        continue
                    if self.watcher.incomplete(path, watched_batch[path]):
                        valid, reason = False, "Tệp chưa chép xong hoặc bị hỏng. Kiểm tra lại Excel."
                elif valid and is_file_locked(path):
                    valid, reason = False, "Tệp đang mở. Đóng Excel rồi chọn lại tệp."
                if valid:
                    valid_files.append(path)
                else:
                    rejected_inputs[path] = reason

            rejected = [dict(filename=p.name, reason=reason) for p, reason in rejected_inputs.items()]

            def finish(result):
                complete(include_rejections(result, rejected))

            if not valid_files and watched_batch is not None and not rejected:
                self.after(0, complete)
                return

            if not valid_files:
                from utils.corrections import remember_import

                root = (Path(output_dir) / "outputs").resolve()
                root.mkdir(parents=True, exist_ok=True)
                with output_store.output_lock(root):
                    to_check, error = remember_import(root, {}, rejected_inputs, {}, skipped=len(rejected))
                self.after(0, finish, {"message": "Chưa nhập được tệp nào.", "processed_count": 0,
                                      "review_count": None if to_check is None else len({i["id"] for i in to_check}),
                                      "review_error": error})
                return

            processor = ReportProcessor(output_dir=Path(output_dir) / "outputs")
            result = processor.process_tdr_files(
                valid_files,
                update_status_callback=self.update_status,
                update_progress_callback=self.update_progress,
                overwrite=overwrite,
                **({"rejected_inputs": rejected_inputs} if rejected_inputs else {}),
                **({"approval": self._approval} if interactive and self._approval else {}),
            )

            end_total_time = time.perf_counter()
            result["time_taken"] = end_total_time - start_total_time

            if watched_batch is not None:
                retryable_names = {
                    item["filename"] for item in result.get("skipped_details", [])
                    if item.get("retryable")
                }
                deferred.update(path for path in valid_files if path.name in retryable_names)
                if result.get("export_failed") and result.get("retryable_export") is True:
                    self.after(0, complete, result)
                    return
                if len(deferred) == len(file_paths) and not result.get("export_failed"):
                    self.after(0, complete)
                    return

            self.after(0, finish, result)

        except Exception as e:
            error_context = {
                "exception_type": type(e).__name__,
                "error_message": str(e),
                "thread": "processing_worker",
            }
            log_error_details("PROCESSING_ERROR", str(e), error_context)
            logging.error(f"Critical error in processing thread: {e}", exc_info=True)
            self.after(
                0, complete, {"fatal": True, "message": "Lỗi nhập báo cáo. Xem nhật ký và thử lại."}, True
            )

    def open_review(self):
        from utils.review_window import ReviewWindow

        if self.review_window is None:
            self.review_window = ReviewWindow(self, self.output_dir / "outputs")
        else:
            self.review_window.deiconify()
            self.review_window.lift()

    def show_review_count(self, count):
        self.review_generation += 1
        self.desktop_state = replace(self.desktop_state, review_total=count)
        if self._state_listener:
            self._state_listener(self.desktop_state)
            return
        caption = f"Cần kiểm tra ({count})" if count else "Cần kiểm tra"
        self.review_button.configure(text=caption, bootstyle=PRIMARY if count else (PRIMARY, OUTLINE))

    def _reload_review(self):
        review = self.review_window
        if review and not review.busy and not review.issue:
            review.reload_after_import()

    def _load_review_count(self):
        from utils.corrections import list_issues
        from utils.review_window import background, file_count

        generation = self.review_generation

        def show(count):
            if generation == self.review_generation:
                self.show_review_count(count)

        background(self, lambda: file_count(list_issues(self.output_dir / "outputs")), show,
                   lambda _: show(None))

    def _show_formula_notice(self, count=None):
        if count is None:
            try:
                count = outdated_count(self.output_dir / "outputs")
            except (OSError, sqlite3.Error) as exc:
                logging.warning("Chưa kiểm tra được phiên bản cách tính: %s", exc)
                return
        if getattr(self, "_state_listener", None):
            self._publish(replace(self.desktop_state, formula_notice=formula_notice(count) if count else ""))
            return
        if count:
            self.formula_label.config(text=formula_notice(count))
            self.formula_label.grid()
        else:
            self.formula_label.grid_remove()

    def on_processing_complete(self, result):
        self._show_formula_notice(result.get("outdated_count"))
        if "review_count" in result or result.get("review_error"):
            self.show_review_count(result.get("review_count"))
            review = self.review_window
            if review and not review.busy:
                if review.issue:
                    review.status.configure(text="Vừa nhập thêm báo cáo. Kiểm tra tệp đang sửa trước khi lưu.")
                elif self.view._after_import is not None:
                    # A list being read refuses to close, so let the promised close go first.
                    self.after(100, self._reload_review)
                else:
                    review.reload_after_import()
        self.set_gui_state(processing=False)

        waiting = result.get("export_failed") and result.get("retryable_export")
        if waiting and self.desktop_state.source != "watch":
            self._manual_retry = self._pending_batch
            self._retry_timer = self.after(4000, self._retry_pending)
        else:
            self._manual_retry = None
        state = self.desktop_state.finish(result, retrying=bool(waiting))
        closing = self.view._after_import is not None
        # Tell what this import did before a store problem can replace the card.
        self._publish(state)
        self.history.record(state)
        if not self._check_store():
            return
        if not closing and not state.retrying and not result.get("export_failed"):
            questions = list(result.get("date_questions") or []) + self._date_queue
            self._date_queue = []
            if questions:
                self._ask_dates(questions)
        if self.email_enabled_var.get() and state.phase != Phase.UNCHANGED:
            self._notify_import(state)

    def _notify_import(self, state):
        # Read Tk variables here. Only credentials lookup and SMTP run off-thread.
        version = self._mail_version
        server, port = self.smtp_server_var.get(), self.smtp_port_var.get()
        recipient = self.recipient_email_var.get()
        session = (self.smtp_user_var.get(), self.smtp_pass_var.get())
        subject = "[TDR] Kết quả nhập " + datetime.now().strftime("%d/%m/%Y %H:%M")
        body = "\n".join([state.message, *(f"{r.filename} · {r.reason}" for r in state.issues)])

        def notify():
            ok = False
            try:
                user, password = get_smtp_credentials() or session
                if user and password:
                    ok = send_notification_email(
                        smtp_server=server, smtp_port=int(port), smtp_user=user, smtp_pass=password,
                        recipient_email=recipient, subject=subject, body=body,
                    )
            except Exception:
                logging.warning("[Email] Không gửi được thông báo.")
            self._mail_events.put((version, ok))

        threading.Thread(target=notify, daemon=True).start()

    def open_output_folder(self):
        output_path = self.output_dir / "outputs"
        if output_path.exists():
            os.startfile(output_path)
        else:
            messagebox.showerror("Chưa có thư mục kết quả", f"Không thấy {output_path}. Nhập một báo cáo trước.")

    def set_gui_state(self, processing: bool):
        if self._state_listener:
            return  # Alternate renderers derive their controls from Phase.
        state = tk.DISABLED if processing else tk.NORMAL
        self.process_button.config(state=state)
        self.review_button.config(state=state)
        self.auto_mode_check.config(state=state)
        self.overwrite_check.config(state=state)
        self.settings_button.config(state=state)
        self.open_folder_button.config(state=tk.NORMAL)

        if processing:
            self.status_label.config(text="🔄 Processing...", bootstyle=INFO)  # type: ignore[call-arg]
            self.progress_bar["value"] = 0
            self.progress_label.config(text="0%")
        else:
            self.progress_bar["value"] = 0
            self.progress_label.config(text="0%")
            if not self.auto_mode_var.get():
                self.status_label.config(
                    text="✅ Ready (Auto-mode OFF).", bootstyle=SUCCESS
                )

    def update_status(self, text: str):
        if not self._state_listener:
            self.after(0, lambda: self.status_label.config(text=f"🔄 {text}"))

    def update_progress(self, current, total):
        if self._state_listener:
            value = int(100 * current / total) if total else 0
            self.after(0, lambda: self._publish(replace(self.desktop_state, progress=value)))
            return
        if total > 0:
            percentage = (current / total) * 100
            self.progress_bar["value"] = percentage
            self.progress_label.config(text=f"{int(percentage)}%")
        else:
            self.progress_bar["value"] = 0
            self.progress_label.config(text="0%")

    def _start_system_tray(self):
        """Khởi chạy pystray icon trong background thread."""
        if not _PYSTRAY_AVAILABLE:
            return
        img = _create_tray_icon_image()
        menu = pystray.Menu(
            pystray.MenuItem("Mở TDR Processor", self._tray_show, default=True),
            pystray.MenuItem(
                "Web Dashboard", lambda *_: self.after(0, self.open_web_dashboard)
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Thoát", self._tray_quit),
        )
        self._tray_icon = pystray.Icon("TDR Processor", img, "TDR Processor", menu)
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _tray_show(self, *_):
        self.after(0, self.deiconify)
        self.after(0, self.lift)

    def _tray_quit(self, *_):
        self.after(0, lambda: self._request_close(True))

    def _force_destroy(self):
        if self.review_window and not self.review_window.close():
            self.review_window.lift()
            return
        self._stop_web_dashboard()
        if self._tray_icon:
            self._tray_icon.stop()
        if self.watcher:
            self.watcher.stop()
        if self.scheduler:
            self.scheduler.stop()
        self.destroy()

    def on_closing(self):
        self._request_close(False)

    def _request_close(self, force):
        from desktop_ui import HIDE_NOTICE
        def hide():
            self.withdraw()
            _send_toast(*HIDE_NOTICE)
        self.view.request_close(bool(self.scheduler and self.scheduler.is_running()),
                                bool(not force and self._tray_icon and getattr(self._tray_icon, "visible", False)),
                                hide, self._force_destroy)


def _close_splash(app) -> None:
    """Take down the packaged start-up picture once the window can be seen."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import pyi_splash  # type: ignore[import-not-found]

        app.update()
        pyi_splash.close()
    except (ImportError, RuntimeError, OSError):
        logging.debug("Không có hình chờ khi mở ứng dụng.")


def _run_dashboard_server() -> None:
    import dashboard_api

    dashboard_api.run_server()


if __name__ == "__main__":
    if "--dashboard-server" in sys.argv:
        _run_dashboard_server()
        sys.exit(0)

    # Đảm bảo các thư mục cần thiết tồn tại trước khi khởi tạo App
    if setup_project_directories(Path.cwd(), REQUIRED_DIRS):
        app = App()
        _close_splash(app)
        app.mainloop()

# main.py
import tkinter as tk
from typing import Optional
from tkinter import filedialog, messagebox, scrolledtext
import logging
from pathlib import Path
import os
from datetime import datetime
import queue
import threading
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
    from utils.file_utils import is_file_locked, setup_project_directories
    from utils.watcher import Watcher, file_version
    from utils.scheduler import TaskScheduler
    from utils.email_notifier import send_notification_email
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
        get_credential_storage_info,
        test_smtp_connection,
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
        # S4-10: Load tkdnd Tcl extension thủ công vào interpreter hiện tại
        self._dnd_active = False
        if _TKDND_AVAILABLE:
            try:
                self.tk.call("package", "require", "tkdnd")
                self.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                self.dnd_bind("<<Drop>>", self._on_files_dropped)  # type: ignore[attr-defined]
                self._dnd_active = True
            except Exception as e:
                logging.debug(f"[DnD] tkdnd Tcl extension không khả dụng: {e}")
        self._tray_icon = None
        self.title(f"📦 {config.APP_TITLE} v{config.APP_VERSION}")
        self.geometry("800x600")
        self.protocol(
            "WM_DELETE_WINDOW", self.on_closing
        )  # Sửa lỗi: Gọi đến hàm on_closing đã được định nghĩa

        self.output_dir = Path.cwd()
        self.log_queue: queue.Queue = queue.Queue()
        self.processor_thread: Optional[threading.Thread] = None
        self.watcher: Optional[Watcher] = None
        self._watch_in_flight = False
        self.scheduler: Optional[TaskScheduler] = None
        self.settings_window: Optional[tk.Toplevel] = None

        if not setup_project_directories(Path.cwd(), REQUIRED_DIRS):
            self.destroy()
            return

        self.load_settings()
        self.create_widgets()
        self.setup_logging()
        try:
            output_store.recover_pending(self.output_dir / "outputs")
        except OSError as error:
            logging.warning("[Khôi phục kết quả] %s", error)
            self.status_label.config(
                text="Chưa khôi phục được kết quả. Xem nhật ký.", bootstyle=WARNING
            )
        self.after(100, self.process_log_queue)
        self.after(2000, self.check_watched_files)
        self.init_scheduler()
        self.after(500, self._start_system_tray)  # S4-3: System tray

    def load_settings(self):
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
            "schedule_time": self.schedule_time_var.get(),
            "schedule_enabled": self.schedule_enabled_var.get(),
            "email_enabled": self.email_enabled_var.get(),
            "recipient_email": self.recipient_email_var.get(),
            "smtp_server": self.smtp_server_var.get(),
            "smtp_port": self.smtp_port_var.get(),
            # smtp_user and smtp_pass are stored securely via credential_manager
        }
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=4)
        except Exception as e:
            logging.error(f"Lỗi ghi file settings: {e}")

    def init_scheduler(self):
        self.scheduler = TaskScheduler(job_func=self.run_scheduled_task)
        if self.schedule_enabled_var.get():
            time_str = self.schedule_time_var.get()
            self.scheduler.set_schedule(time_str)
            self.scheduler.start()

    def run_scheduled_task(self):
        logging.info("[Scheduler] Bắt đầu tác vụ đã lên lịch...")
        self.status_label.config(text="⏰ Đang chạy tác vụ đã lên lịch...")
        input_path = Path("data_input")
        if not input_path.exists() or not any(input_path.iterdir()):
            logging.info(
                "[Scheduler] Thư mục 'data_input' trống. Không có gì để xử lý."
            )
            return

        files_to_process = list(input_path.glob("*.xlsx")) + list(
            input_path.glob("*.xls")
        )
        if files_to_process:
            self.start_processing(input_files=files_to_process, from_scheduler=True)
        else:
            logging.info(
                "[Scheduler] Không tìm thấy file Excel nào trong 'data_input'."
            )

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
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text_widget.config(state=tk.NORMAL)
                self.log_text_widget.insert(tk.END, msg + "\n")
                self.log_text_widget.see(tk.END)
                self.log_text_widget.config(state=tk.DISABLED)
        except queue.Empty:
            pass
        finally:
            self.after(100, self.process_log_queue)

    def create_widgets(self):
        main_frame = ttkb.Frame(self, padding="10")
        main_frame.pack(expand=True, fill=tk.BOTH)
        main_frame.columnconfigure(0, weight=1)
        main_frame.rowconfigure(3, weight=1)

        status_progress_frame = ttkb.Frame(main_frame)
        status_progress_frame.grid(row=0, column=0, sticky="ew", pady=(5, 10), padx=5)
        status_progress_frame.columnconfigure(0, weight=1)

        self.status_label = ttkb.Label(
            status_progress_frame,
            text="✅ Ready...",
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, columnspan=2, sticky="ew")

        self.progress_bar = ttkb.Progressbar(
            status_progress_frame,
            orient="horizontal",
            length=300,
            mode="determinate",
            bootstyle=SUCCESS,
        )
        self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(5, 0), padx=(0, 5))

        self.progress_label = ttkb.Label(
            status_progress_frame, text="0%", font=("Segoe UI", 10), width=5, anchor="e"
        )
        self.progress_label.grid(row=1, column=1, sticky="e", pady=(5, 0))

        button_frame = ttkb.Frame(main_frame)
        button_frame.grid(row=1, column=0, pady=(15, 15))

        self.process_button = ttkb.Button(
            button_frame,
            text="📁 Select files",
            command=self.start_processing,
            width=15,
            bootstyle=PRIMARY,
        )
        self.process_button.pack(side=tk.LEFT, padx=5)

        self.pbi_button = ttkb.Button(
            button_frame,
            text="📊 Open Power BI Report",
            command=self.open_powerbi_report,
            width=25,
            bootstyle=SUCCESS,
        )
        self.pbi_button.pack(side=tk.LEFT, padx=5)

        self.dashboard_button = ttkb.Button(
            button_frame,
            text="📈 Open Web Dashboard",
            command=self.open_web_dashboard,
            width=25,
            bootstyle="info",
        )
        self.dashboard_button.pack(side=tk.LEFT, padx=5)

        self.open_folder_button = ttkb.Button(
            button_frame,
            text="📂 Open Output folder",
            command=self.open_output_folder,
            width=25,
            bootstyle=SECONDARY,
        )
        self.open_folder_button.pack(side=tk.LEFT, padx=5)

        options_frame = ttkb.Frame(main_frame)
        options_frame.grid(row=2, column=0, pady=5)

        self.overwrite_var = tk.BooleanVar(value=False)
        self.overwrite_check = ttkb.Checkbutton(
            options_frame,
            text="Process previously processed files",
            variable=self.overwrite_var,
            bootstyle="round-toggle",
        )
        self.overwrite_check.pack(side=tk.LEFT, padx=10)

        self.auto_mode_var = tk.BooleanVar(value=False)
        self.auto_mode_check = ttkb.Checkbutton(
            options_frame,
            text="Auto-process new files",
            variable=self.auto_mode_var,
            bootstyle="success-round-toggle",
            command=self.toggle_auto_mode,
        )
        self.auto_mode_check.pack(side=tk.LEFT, padx=10)

        self.settings_button = ttkb.Button(
            options_frame,
            text="⚙️ Settings",
            command=self.open_settings_window,
            width=15,
            bootstyle=(DARK, OUTLINE),
        )
        self.settings_button.pack(side=tk.LEFT, padx=10)

        self.toggle_log_button = ttkb.Button(
            options_frame,
            text="🔽 Show Log",
            command=self.toggle_log_visibility,
            width=15,
            bootstyle=(INFO, OUTLINE),
        )
        self.toggle_log_button.pack(side=tk.LEFT, padx=10)

        # S4-10: Drop zone — hiển thị hướng dẫn kéo thả (active khi tkdnd available)
        drop_hint = (
            "📂 Kéo & thả file .xlsx/.xls vào đây để xử lý" if self._dnd_active else ""
        )
        if drop_hint:
            self.drop_zone_label = ttkb.Label(
                main_frame,
                text=drop_hint,
                font=("Segoe UI", 9, "italic"),
                foreground="#6c757d",
                anchor="center",
            )
            self.drop_zone_label.grid(row=2, column=0, sticky="ew", pady=(0, 4), padx=5)
            if self._dnd_active:
                try:
                    self.drop_zone_label.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                    self.drop_zone_label.dnd_bind("<<Drop>>", self._on_files_dropped)  # type: ignore[attr-defined]
                except Exception as e:
                    logging.debug(f"[DnD] Không thể đăng ký drop zone: {e}")

        self.log_frame = ttkb.LabelFrame(main_frame, text="📝 Activity Log")
        self.log_frame.grid(row=3, column=0, sticky="nsew", pady=(0, 5), padx=5)
        self.log_frame.columnconfigure(0, weight=1)
        self.log_frame.rowconfigure(0, weight=1)

        self.log_text_widget = scrolledtext.ScrolledText(
            self.log_frame, wrap=tk.WORD, font=("Consolas", 9), height=10
        )
        self.log_text_widget.grid(row=0, column=0, sticky="nsew")
        self.log_text_widget.config(state=tk.DISABLED)
        self.log_frame.grid_remove()

        footer_frame = ttkb.Frame(main_frame, bootstyle=LIGHT)  # type: ignore[call-arg]
        footer_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0), padx=5)
        footer_frame.columnconfigure(0, weight=1)

        current_year = datetime.now().year
        footer_text = f"Developed by: Tien-Tan Thuan Port | Version {config.APP_VERSION} | © {current_year}"

        developed_by_label = ttkb.Label(
            footer_frame, text=footer_text, font=("Segoe UI", 8), anchor="e"
        )
        developed_by_label.grid(row=0, column=1, sticky="e", padx=10, pady=3)

    def toggle_log_visibility(self):
        if self.log_frame.winfo_viewable():
            self.log_frame.grid_remove()
            self.toggle_log_button.config(text="🔽 Show Log")
        else:
            self.log_frame.grid()
            self.toggle_log_button.config(text="🔼 Hide Log")

    def toggle_auto_mode(self):
        if self.auto_mode_var.get():
            input_path = Path("data_input")
            if not self.watcher:
                self.watcher = Watcher(input_path)
            self.watcher.start()
            self.status_label.config(
                text="👀 Auto-mode ON. Watching 'data_input' folder..."
            )
        else:
            if self.watcher:
                self.watcher.stop()
            self.status_label.config(text="✅ Ready (Auto-mode OFF).")

    def check_watched_files(self):
        try:
            busy = self.processor_thread and self.processor_thread.is_alive()
            if self.watcher and not busy and not self._watch_in_flight:
                batch = self.watcher.ready_files()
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

    def _kill_existing_process(self, port: int = 8503):
        """Kill any process occupying the given port (Windows)."""
        try:
            result = subprocess.run(
                ["netstat", "-ano"], capture_output=True, text=True, timeout=5
            )
            for line in result.stdout.splitlines():
                if f":{port} " in line and "LISTENING" in line:
                    pid = line.strip().split()[-1]
                    subprocess.run(
                        ["taskkill", "/F", "/PID", pid], capture_output=True, timeout=5
                    )
                    logging.info(
                        f"[Dashboard] Đã kill process cũ trên cổng {port} (PID {pid})."
                    )
        except Exception as e:
            logging.warning(f"[Dashboard] Không thể kill process cũ: {e}")

    def _open_browser_after_delay(self, port: int = 8503):
        """Open browser after a short delay using threading.Timer (non-blocking)."""
        threading.Timer(3.0, webbrowser.open, args=[f"http://localhost:{port}/"]).start()

    def open_web_dashboard(self):
        app_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
        dashboard_script = app_dir / "dashboard_api.py"
        is_frozen = getattr(sys, "frozen", False)
        if not is_frozen and not dashboard_script.exists():
            messagebox.showerror(
                "Lỗi", f"Không tìm thấy file dashboard: {dashboard_script}"
            )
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

        port = 8503
        logging.info(f"[Dashboard] Đang khởi chạy Flask Dashboard trên cổng {port}...")
        try:
            startupinfo = None
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

            self._kill_existing_process(port)

            if is_frozen:
                command = [sys.executable, "--dashboard-server"]
            else:
                command = [sys.executable, str(dashboard_script)]
            env = os.environ.copy()
            env["TDR_DASH_PORT"] = str(port)
            env["TDR_DASH_HOST"] = "127.0.0.1"
            env["TDR_AUTH_DISABLED"] = "true"
            env.pop("TDR_API_TOKEN", None)
            env["TDR_WORKDIR"] = str(self.output_dir)
            env["TDR_DB_PATH"] = str(self.output_dir / "outputs" / "tdr_master.db")

            subprocess.Popen(
                command,
                startupinfo=startupinfo,
                cwd=str(Path.cwd()),
                env=env,
            )
            self.status_label.config(
                text="📈 Web Dashboard đang chạy trên trình duyệt..."
            )
            self._open_browser_after_delay(port)

        except Exception as e:
            logging.error(f"Lỗi khi khởi chạy dashboard: {e}", exc_info=True)
            messagebox.showerror("Lỗi", f"Không thể khởi chạy Web Dashboard.\nLỗi: {e}")

    def open_settings_window(self):
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return

        self.settings_window = ttkb.Toplevel(master=self, title="Settings")  # type: ignore[attr-defined]
        self.settings_window.geometry("450x500")

        schedule_frame = ttkb.LabelFrame(self.settings_window, text="⏰ Daily Schedule")
        schedule_frame.pack(pady=10, padx=10, fill="x")
        ttkb.Checkbutton(
            schedule_frame,
            text="Enable daily schedule",
            variable=self.schedule_enabled_var,
            bootstyle="success-round-toggle",
        ).pack(anchor="w")

        time_entry_frame = ttkb.Frame(schedule_frame)
        time_entry_frame.pack(pady=5, fill="x")
        ttkb.Label(time_entry_frame, text="Run at (HH:MM):").pack(side="left", padx=5)
        ttkb.Entry(
            time_entry_frame, textvariable=self.schedule_time_var, width=10
        ).pack(side="left")

        email_frame = ttkb.LabelFrame(
            self.settings_window, text="📧 Email Notification"
        )
        email_frame.pack(pady=10, padx=10, fill="x")
        ttkb.Checkbutton(
            email_frame,
            text="Enable email notifications",
            variable=self.email_enabled_var,
            bootstyle="success-round-toggle",
        ).pack(anchor="w")

        grid_frame = ttkb.Frame(email_frame)
        grid_frame.pack(fill="x", padx=5, pady=5)
        grid_frame.columnconfigure(1, weight=1)

        ttkb.Label(grid_frame, text="Recipient Email:").grid(
            row=0, column=0, sticky="w", pady=2
        )
        ttkb.Entry(grid_frame, textvariable=self.recipient_email_var).grid(
            row=0, column=1, sticky="ew", pady=2
        )
        ttkb.Label(grid_frame, text="SMTP Server:").grid(
            row=1, column=0, sticky="w", pady=2
        )
        ttkb.Entry(grid_frame, textvariable=self.smtp_server_var).grid(
            row=1, column=1, sticky="ew", pady=2
        )
        ttkb.Label(grid_frame, text="SMTP Port:").grid(
            row=2, column=0, sticky="w", pady=2
        )
        ttkb.Entry(grid_frame, textvariable=self.smtp_port_var).grid(
            row=2, column=1, sticky="ew", pady=2
        )

        # SMTP Credentials section with secure storage
        cred_frame = ttkb.LabelFrame(
            email_frame, text="🔐 SMTP Credentials (Secure Storage)"
        )
        cred_frame.pack(fill="x", padx=5, pady=5)
        cred_frame.columnconfigure(1, weight=1)

        # Show credential storage status
        self.cred_status_var = tk.StringVar(
            value=f"Status: {get_credential_storage_info()}"
        )
        ttkb.Label(
            cred_frame, textvariable=self.cred_status_var, bootstyle="info"
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=2)

        ttkb.Label(cred_frame, text="SMTP User:").grid(
            row=1, column=0, sticky="w", pady=2
        )
        ttkb.Entry(cred_frame, textvariable=self.smtp_user_var).grid(
            row=1, column=1, sticky="ew", pady=2
        )
        ttkb.Label(cred_frame, text="SMTP Password:").grid(
            row=2, column=0, sticky="w", pady=2
        )
        ttkb.Entry(cred_frame, textvariable=self.smtp_pass_var, show="*").grid(
            row=2, column=1, sticky="ew", pady=2
        )

        # Buttons for credential management
        btn_frame = ttkb.Frame(cred_frame)
        btn_frame.grid(row=3, column=0, columnspan=2, pady=5)
        ttkb.Button(
            btn_frame,
            text="🔗 Test Connection",
            command=self._test_smtp_connection,
            bootstyle=INFO,
        ).pack(side="left", padx=2)
        ttkb.Button(
            btn_frame,
            text="💾 Save Credentials",
            command=self._save_smtp_credentials,
            bootstyle=SUCCESS,
        ).pack(side="left", padx=2)
        ttkb.Button(
            btn_frame,
            text="🗑️ Clear Credentials",
            command=self._clear_smtp_credentials,
            bootstyle=DANGER + OUTLINE,
        ).pack(side="left", padx=2)

        # Info label
        ttkb.Label(
            cred_frame,
            text="⚠️ Credentials are stored securely (not in config files)",
            bootstyle="warning",
            font=("", 8),
        ).grid(row=4, column=0, columnspan=2, sticky="w")

        save_button = ttkb.Button(
            self.settings_window,
            text="Save and Apply Settings",
            command=self.apply_settings,
            bootstyle=SUCCESS,
        )
        save_button.pack(pady=20)

    def _test_smtp_connection(self):
        """Test SMTP connection with current credentials."""
        smtp_user = self.smtp_user_var.get().strip()
        smtp_pass = self.smtp_pass_var.get()
        smtp_server = self.smtp_server_var.get().strip()

        try:
            smtp_port = int(self.smtp_port_var.get())
        except ValueError:
            messagebox.showerror(
                "Error", "Invalid SMTP port", parent=self.settings_window or self
            )
            return

        if not all([smtp_user, smtp_pass, smtp_server]):
            messagebox.showwarning(
                "Warning",
                "Please fill in SMTP User, Password and Server",
                parent=self.settings_window or self,
            )
            return

        success, message = test_smtp_connection(
            smtp_server, smtp_port, smtp_user, smtp_pass
        )
        if success:
            messagebox.showinfo("Success", message, parent=self.settings_window or self)
        else:
            messagebox.showerror(
                "Connection Failed", message, parent=self.settings_window or self
            )

    def _save_smtp_credentials(self):
        """Save SMTP credentials to secure storage."""
        smtp_user = self.smtp_user_var.get().strip()
        smtp_pass = self.smtp_pass_var.get()

        if not smtp_user or not smtp_pass:
            messagebox.showwarning(
                "Warning",
                "Please enter both SMTP User and Password",
                parent=self.settings_window or self,
            )
            return

        if save_smtp_credentials(smtp_user, smtp_pass):
            self._credentials_configured = True
            self.cred_status_var.set(f"Status: {get_credential_storage_info()}")
            messagebox.showinfo(
                "Success", "Credentials saved securely!", parent=self.settings_window or self
            )
        else:
            messagebox.showerror(
                "Error", "Failed to save credentials", parent=self.settings_window or self
            )

    def _clear_smtp_credentials(self):
        """Clear stored SMTP credentials."""
        if messagebox.askyesno(
            "Confirm",
            "Are you sure you want to clear stored credentials?",
            parent=self.settings_window or self,
        ):
            delete_smtp_credentials()
            self.smtp_user_var.set("")
            self.smtp_pass_var.set("")
            self._credentials_configured = False
            self.cred_status_var.set("Status: Not Configured")
            messagebox.showinfo(
                "Success", "Credentials cleared", parent=self.settings_window or self
            )

    def apply_settings(self):
        try:
            schedule_enabled = self.schedule_enabled_var.get()
            schedule_time = self.schedule_time_var.get()
            email_enabled = self.email_enabled_var.get()
            recipient_email = self.recipient_email_var.get().strip()
            smtp_port_str = self.smtp_port_var.get().strip()

            if schedule_enabled:
                time.strptime(schedule_time, "%H:%M")

            if email_enabled:
                # Use unified validator from input_validator module
                try:
                    smtp_port_int = int(smtp_port_str)
                except (ValueError, TypeError):
                    raise ValueError("SMTP Port must be a number.")
                port_valid, port_error = validate_smtp_port(smtp_port_int)
                if not port_valid:
                    raise ValueError(f"Invalid SMTP Port: {port_error}")

                email_valid, email_error = validate_email(recipient_email)
                if not email_valid:
                    raise ValueError(f"Invalid recipient email: {email_error}")

                # Check for credentials in secure storage or session
                creds = get_smtp_credentials()
                has_session_creds = (
                    self.smtp_user_var.get() and self.smtp_pass_var.get()
                )
                if not creds and not has_session_creds:
                    raise ValueError(
                        "SMTP credentials not configured. Please save credentials first."
                    )

        except ValueError as e:
            messagebox.showerror(
                "Validation Error", str(e), parent=self.settings_window or self
            )
            return

        self.save_settings()

        if self.schedule_enabled_var.get():
            time_str = self.schedule_time_var.get()
            if self.scheduler is not None:
                self.scheduler.set_schedule(time_str)
                if not self.scheduler.is_running():
                    self.scheduler.start()
            logging.info(
                f"[Scheduler] Đã áp dụng lịch chạy hàng ngày vào lúc {time_str}."
            )
        else:
            if self.scheduler is not None:
                if self.scheduler.is_running():
                    self.scheduler.stop()
                self.scheduler.clear_schedule()
            logging.info("[Scheduler] Lịch chạy hàng ngày đã được tắt.")

        messagebox.showinfo(
            "Saved",
            "Settings have been saved and applied.",
            parent=self.settings_window or self,
        )
        if self.settings_window is not None:
            self.settings_window.destroy()

    def start_processing(self, input_files=None, from_scheduler=False, *, watched_batch=None):
        if self.processor_thread and self.processor_thread.is_alive():
            messagebox.showwarning(
                "Processing", "Another process is already running. Please wait."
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

        self.set_gui_state(processing=True)
        overwrite = self.overwrite_var.get() if watched_batch is None else False
        self.processor_thread = threading.Thread(
            target=self.processing_worker,
            args=(files_to_process, self.output_dir, overwrite),
            kwargs={"watched_batch": watched_batch} if watched_batch is not None else {},
            daemon=True,
        )
        self.processor_thread.start()
        if watched_batch is not None:
            self._watch_in_flight = True
        return True

    def processing_worker(self, file_paths, output_dir, overwrite, *, watched_batch=None):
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
                        if self.watcher.retry_export(retry_batch):
                            logging.warning(
                                "[Watch] Lưu kết quả tạm thời thất bại. Sẽ tự thử lại. %s",
                                result.get("message", ""),
                            )
                        self.set_gui_state(processing=False)
                        return
                    self.watcher.finish_export_retry(watched_batch)
                    if watch_failed or (result and result.get("export_failed")):
                        self.watcher.retry_on_restart(watched_batch)
                if result is None:
                    self.set_gui_state(processing=False)
                else:
                    self.on_processing_complete(result)
            finally:
                if watched_batch is not None:
                    self._watch_in_flight = False

        try:
            valid_files = []
            locked_files_log = []
            invalid_files_log = []
            rejected = []

            for path in file_paths:
                if watched_batch is not None and (
                    file_version(path) != watched_batch[path] or is_file_locked(path)
                ):
                    deferred.add(path)
                    continue
                self.update_status(f"Validating file: {path.name}")

                # SECURITY: Validate file path to prevent traversal attacks
                is_valid, error = validate_file_path(str(path))
                if not is_valid:
                    logging.error(f"File path validation failed: {error}")
                    invalid_files_log.append(f"{path.name}: {error}")
                    rejected.append({"filename": path.name, "reason": error})
                    continue

                # SECURITY: Validate Excel file type and size
                try:
                    is_valid, error = validate_excel_file(str(path), max_size_mb=100)
                except (FileNotFoundError, PermissionError):
                    if watched_batch is None:
                        raise
                    deferred.add(path)
                    continue
                if watched_batch is not None and (
                    file_version(path) != watched_batch[path] or is_file_locked(path)
                ):
                    deferred.add(path)
                    continue
                if not is_valid:
                    logging.error(f"File validation failed: {error}")
                    invalid_files_log.append(f"{path.name}: {error}")
                    rejected.append({"filename": path.name, "reason": error})
                    continue

                if watched_batch is None and is_file_locked(path):
                    locked_files_log.append(path.name)
                    rejected.append({"filename": path.name, "reason": "File locked"})
                else:
                    valid_files.append(path)

            # Serialize dialogs on the Tk thread. A nested completion modal
            # can otherwise hide the invalid-file warning for an empty batch.
            def finish(result):
                if invalid_files_log:
                    messagebox.showwarning(
                        "Invalid Files",
                        "The following files were skipped:\n\n" + "\n".join(invalid_files_log),
                    )
                if locked_files_log:
                    messagebox.showwarning(
                        "File Locked",
                        "Files in use were skipped:\n\n" + "\n".join(locked_files_log),
                    )
                complete(include_rejections(result, rejected))

            if not valid_files and watched_batch is not None and not rejected:
                self.after(0, complete)
                return

            if not valid_files:
                self.after(0, finish, {"message": "No valid files to process.", "processed_count": 0})
                return

            processor = ReportProcessor(output_dir=Path(output_dir) / "outputs")
            result = processor.process_tdr_files(
                valid_files,
                update_status_callback=self.update_status,
                update_progress_callback=self.update_progress,
                overwrite=overwrite,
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
                0, complete, {"message": f"Critical error: {e}"}, True
            )

    def on_processing_complete(self, result):
        self.set_gui_state(processing=False)

        base_message = result.get("message", "Processing completed without a message.")
        time_taken = result.get("time_taken")
        processed_count = result.get("processed_count", 0)
        skipped_count = result.get("skipped_count", 0)
        skipped_details = result.get("skipped_details", [])
        processing_errors = [
            item
            for item in skipped_details
            if item.get("reason") != "Đã được xử lý trước đó"
        ]

        final_message = f"{base_message}\n\n"
        final_message += f"- New files processed: {processed_count}\n"
        final_message += f"- Files skipped: {skipped_count}\n"
        if time_taken is not None:
            final_message += f"- Execution time: {time_taken:.2f} seconds."
        if processing_errors:
            final_message += "\n\nFiles requiring review:"
            for item in processing_errors[:10]:
                final_message += (
                    f"\n- {item.get('filename', '?')}: "
                    f"{item.get('reason', 'Unknown error')}"
                )
            if len(processing_errors) > 10:
                final_message += f"\n- {len(processing_errors) - 10} more files require review."

        if self.email_enabled_var.get():
            outcome = "Export failed" if result.get("export_failed") else "Processing Complete"
            subject = f"[TDR Processor] {outcome} - {datetime.now().strftime('%Y-%m-%d %H:%M')}"
            try:
                port = int(self.smtp_port_var.get())
                # Get credentials from secure storage first, fallback to session vars
                creds = get_smtp_credentials()
                if creds:
                    smtp_user, smtp_pass = creds
                else:
                    # Fallback to session-only credentials
                    smtp_user = self.smtp_user_var.get()
                    smtp_pass = self.smtp_pass_var.get()

                if smtp_user and smtp_pass:
                    send_notification_email(
                        smtp_server=self.smtp_server_var.get(),
                        smtp_port=port,
                        smtp_user=smtp_user,
                        smtp_pass=smtp_pass,
                        recipient_email=self.recipient_email_var.get(),
                        subject=subject,
                        body=final_message,
                    )
                else:
                    logging.warning(
                        "[Email] SMTP credentials not configured. Email not sent."
                    )
            except ValueError:
                logging.error("[Email] Cổng SMTP không hợp lệ. Phải là một số.")
            except Exception as e:
                logging.error(f"[Email] Lỗi không xác định khi cố gắng gửi email: {e}")

        if result.get("export_failed"):
            self.status_label.config(text="Export failed", bootstyle=WARNING)
            messagebox.showerror("Export failed", final_message)
            return

        if (
            result.get("errors")
            or "error" in base_message.lower()
            or "no data" in base_message.lower()
            or processed_count == 0
            or processing_errors
        ):
            self.status_label.config(
                text="⚠️ Completed with warnings", bootstyle=WARNING
            )
            _send_toast(
                "TDR Processor ⚠️",
                f"Hoàn thành với cảnh báo.\n{processed_count} file xử lý, {skipped_count} bỏ qua.",
            )
            messagebox.showwarning("Processing Result", final_message)
        else:
            self.status_label.config(text="✅ Processing successful", bootstyle=SUCCESS)  # type: ignore[call-arg]
            # S4-11: Toast notification khi xử lý xong
            _send_toast(
                "TDR Processor ✅",
                f"Hoàn thành! {processed_count} file, {skipped_count} bỏ qua."
                + (f" ({time_taken:.1f}s)" if time_taken else ""),
            )
            messagebox.showinfo("Complete", final_message)
            if messagebox.askyesno(
                "Open Folder", "Would you like to open the output folder?"
            ):
                self.open_output_folder()

    def open_output_folder(self):
        output_path = self.output_dir / "outputs"
        if output_path.exists():
            os.startfile(output_path)
        else:
            messagebox.showerror("Error", f"Folder does not exist: {output_path}")

    def set_gui_state(self, processing: bool):
        state = tk.DISABLED if processing else tk.NORMAL
        self.process_button.config(state=state)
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
        self.status_label.config(text=f"🔄 {text}")

    def update_progress(self, current, total):
        if total > 0:
            percentage = (current / total) * 100
            self.progress_bar["value"] = percentage
            self.progress_label.config(text=f"{int(percentage)}%")
        else:
            self.progress_bar["value"] = 0
            self.progress_label.config(text="0%")

    # ── S4-10: Drag & Drop handler ────────────────────────────────────────────
    def _on_files_dropped(self, event):
        """Xử lý file được kéo-thả vào cửa sổ."""
        raw = event.data
        # tkinterdnd2 trả về chuỗi; các đường dẫn có thể bọc trong {}
        import re as _re

        paths = _re.findall(r"\{([^}]+)\}|(\S+)", raw)
        file_paths = [Path(p[0] or p[1]) for p in paths]
        excel_files = [
            p
            for p in file_paths
            if p.suffix.lower() in (".xlsx", ".xls") and p.exists()
        ]
        if excel_files:
            logging.info(f"[DnD] Nhận {len(excel_files)} file(s) từ kéo-thả.")
            self.start_processing(input_files=excel_files)
        else:
            messagebox.showwarning(
                "Drag & Drop", "Chỉ chấp nhận file .xlsx / .xls hợp lệ."
            )

    # ── S4-3: System Tray ─────────────────────────────────────────────────────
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
        if self._tray_icon:
            self._tray_icon.stop()
        self.after(0, self._force_destroy)

    def _force_destroy(self):
        self.save_settings()
        if self.watcher:
            self.watcher.stop()
        if self.scheduler:
            self.scheduler.stop()
        self.destroy()

    def on_closing(self):
        """Nhấn X → minimize xuống system tray (nếu có), hoặc thoát hẳn."""
        if self.processor_thread and self.processor_thread.is_alive():
            if not messagebox.askyesno(
                "Exit", "A process is running. Are you sure you want to exit?"
            ):
                return

        if _PYSTRAY_AVAILABLE and self._tray_icon:
            # Ẩn cửa sổ, tiếp tục chạy trong tray
            self.withdraw()
            return

        self.save_settings()
        if self.watcher:
            self.watcher.stop()
        if self.scheduler:
            self.scheduler.stop()
        self.destroy()


def _run_dashboard_server() -> None:
    import dashboard_api

    print(f"[TDR Dashboard] http://{dashboard_api.DASH_HOST}:{dashboard_api.PORT}")
    if not dashboard_api.DB_PATH.exists():
        print(f"[WARN] Database not found: {dashboard_api.DB_PATH}")
        csv_found = any(
            (dashboard_api.CSV_DIR / f).exists()
            for f in dashboard_api._CSV_MAP.values()
        )
        print(
            f"[INFO] CSV fallback {'available' if csv_found else 'NOT available - run TDR processing first'}"
        )
    dashboard_api.app.run(
        host=dashboard_api.DASH_HOST, port=dashboard_api.PORT, debug=False
    )


if __name__ == "__main__":
    if "--dashboard-server" in sys.argv:
        _run_dashboard_server()
        sys.exit(0)

    # Đảm bảo các thư mục cần thiết tồn tại trước khi khởi tạo App
    if setup_project_directories(Path.cwd(), REQUIRED_DIRS):
        app = App()
        app.mainloop()

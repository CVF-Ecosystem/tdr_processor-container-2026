"""Manage the loopback Dashboard process launched by the desktop app."""

import errno
import http.client
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time


HOST = "127.0.0.1"
PORT = 8503
READY_ENV = "TDR_DESKTOP_DASH_READY"
READY_PATH = "/_desktop_ready"
PORT_IN_USE_EXIT = 98
STARTUP_TIMEOUT = 15


class DashboardStartupError(RuntimeError):
    pass


class DashboardProcess:
    def __init__(self, work_dir: Path, port: int = PORT):
        self.work_dir = work_dir.resolve()
        self.port = port
        self.url = f"http://{HOST}:{port}/"
        self._process = None
        self._ready_token = ""
        self._deadline = 0.0

    def start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._deadline = time.monotonic() + STARTUP_TIMEOUT
            return
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--dashboard-server"]
        else:
            script = Path(__file__).resolve().parents[1] / "dashboard_api.py"
            if not script.is_file():
                raise DashboardStartupError(f"Không tìm thấy tệp Dashboard: {script}")
            command = [sys.executable, str(script)]

        self._ready_token = secrets.token_urlsafe(24)
        env = dict(
            os.environ,
            TDR_DASH_HOST=HOST,
            TDR_DASH_PORT=str(self.port),
            TDR_AUTH_DISABLED="true",
            TDR_WORKDIR=str(self.work_dir),
            TDR_DB_PATH=str(self.work_dir / "outputs" / "tdr_master.db"),
        )
        env[READY_ENV] = self._ready_token
        env.pop("TDR_API_TOKEN", None)
        # Keep the same PyInstaller environment so a one-file child uses the
        # parent's extracted files and the Popen handle tracks the server.
        env.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
        env["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] = "1"
        self._process = subprocess.Popen(
            command,
            cwd=self.work_dir,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            stdin=subprocess.DEVNULL,
        )
        self._deadline = time.monotonic() + STARTUP_TIMEOUT

    def ready(self) -> bool:
        if self._process is None:
            raise DashboardStartupError("Web Dashboard chưa được khởi chạy.")
        code = self._process.poll()
        if code == PORT_IN_USE_EXIT:
            raise DashboardStartupError(
                f"Cổng {self.port} đang được chương trình khác sử dụng."
            )
        if code is not None:
            raise DashboardStartupError(f"Web Dashboard đã dừng (mã {code}).")

        token = self._ready_token.encode("ascii")
        connection = http.client.HTTPConnection(HOST, self.port, timeout=0.1)
        try:
            connection.request("GET", READY_PATH)
            response = connection.getresponse()
            if (
                response.status == 200
                and response.read(len(token) + 1) == token
                and self._process.poll() is None
            ):
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        if time.monotonic() >= self._deadline:
            raise DashboardStartupError("Web Dashboard không phản hồi kịp.")
        return False

    def stop(self) -> None:
        process = self._process
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            logging.exception("[Dashboard] Không xác nhận được tiến trình đã dừng.")
        finally:
            if process.poll() is not None:
                self._process = None


def serve_desktop_dashboard(app, port: int, token: str) -> None:
    from werkzeug.serving import ThreadedWSGIServer

    class DesktopServer(ThreadedWSGIServer):
        allow_reuse_address = os.name != "nt"

        def server_bind(self):
            if os.name == "nt":
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                super().server_bind()
            except OSError as error:
                # Windows can report access denied when the existing listener
                # requested exclusive use of this port.
                windows_error = getattr(error, "winerror", None)
                if error.errno == errno.EADDRINUSE or windows_error in (10013, 10048):
                    raise SystemExit(PORT_IN_USE_EXIT) from error
                raise

    def application(environ, start_response):
        if environ["PATH_INFO"] == READY_PATH:
            body = token.encode("ascii")
            start_response(
                "200 OK",
                [("Content-Type", "text/plain"), ("Content-Length", str(len(body)))],
            )
            return [body]
        return app(environ, start_response)

    with DesktopServer(HOST, port, application) as server:
        server.serve_forever()

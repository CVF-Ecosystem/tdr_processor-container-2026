import http.client
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from utils import dashboard_process
from utils.dashboard_process import DashboardProcess, DashboardStartupError


@pytest.fixture
def work_dir(monkeypatch):
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    with TemporaryDirectory(prefix="tdr-dashboard-test-") as directory:
        yield Path(directory)


def _available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_until_ready(dashboard):
    while not dashboard.ready():
        time.sleep(0.05)


def test_launch_reuse_stop_and_restart_owned_dashboard(work_dir):
    dashboard = DashboardProcess(work_dir, _available_port())
    connection = http.client.HTTPConnection("127.0.0.1", dashboard.port, timeout=2)
    try:
        dashboard.start()
        starting = dashboard._process
        dashboard.start()
        assert dashboard._process is starting
        _wait_until_ready(dashboard)
        connection.request("GET", "/")
        response = connection.getresponse()
        assert (response.status, response.headers["Location"]) == (302, "/moi/")
        response.read()
        connection.close()

        dashboard.start()
        assert dashboard._process is starting
        assert dashboard.ready()
        dashboard.stop()
        assert starting.poll() is not None
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", dashboard.port), timeout=0.5)

        dashboard.start()
        assert dashboard._process is not starting
        _wait_until_ready(dashboard)
    finally:
        connection.close()
        dashboard.stop()


def test_foreign_http_listener_never_counts_as_ready_or_gets_stopped(work_dir):
    foreign_script = """
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"unrelated listener")

server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
"""
    with subprocess.Popen(
        [sys.executable, "-B", "-c", foreign_script],
        cwd=work_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as foreign:
        dashboard = None
        connection = None
        try:
            port = int(foreign.stdout.readline())
            dashboard = DashboardProcess(work_dir, port)
            dashboard.start()
            with pytest.raises(DashboardStartupError, match=f"Cổng {port}"):
                _wait_until_ready(dashboard)
            dashboard.stop()

            assert foreign.poll() is None
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request("GET", "/")
            assert connection.getresponse().read() == b"unrelated listener"
        finally:
            if connection is not None:
                connection.close()
            if dashboard is not None:
                dashboard.stop()
            if foreign.poll() is None:
                foreign.terminate()
                foreign.wait(timeout=2)


def test_stop_during_startup_and_on_startup_timeout(work_dir, monkeypatch):
    dashboard = DashboardProcess(work_dir, _available_port())
    child = Mock()
    child.poll.return_value = None
    connection = Mock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = b"wrong token"
    monkeypatch.setattr(dashboard_process.subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(
        dashboard_process.http.client, "HTTPConnection", Mock(return_value=connection)
    )
    now = Mock(return_value=1.0)
    monkeypatch.setattr(dashboard_process.time, "monotonic", now)
    dashboard.start()
    assert not dashboard.ready()
    now.return_value += dashboard_process.STARTUP_TIMEOUT
    with pytest.raises(DashboardStartupError, match="không phản hồi"):
        dashboard.ready()
    child.wait.side_effect = lambda **_: setattr(child.poll, "return_value", 0)
    dashboard.stop()
    dashboard.stop()
    child.terminate.assert_called_once()
    child.kill.assert_not_called()


def test_frozen_launch_uses_current_executable_and_inherited_extraction(work_dir, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(dashboard_process.subprocess, "Popen", launch)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("PYINSTALLER_RESET_ENVIRONMENT", "1")
    monkeypatch.setenv("TDR_API_TOKEN", "synthetic-token")

    dashboard = DashboardProcess(work_dir)
    dashboard.start()
    args, kwargs = launch.call_args
    assert args == ([sys.executable, "--dashboard-server"],)
    assert kwargs["cwd"] == work_dir.resolve()  # A runner may give the short 8.3 name.
    assert kwargs["env"]["TDR_DASH_HOST"] == "127.0.0.1"
    assert kwargs["env"]["TDR_DASH_PORT"] == "8503"
    assert kwargs["env"]["TDR_AUTH_DISABLED"] == "true"
    assert "TDR_API_TOKEN" not in kwargs["env"]
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in kwargs["env"]

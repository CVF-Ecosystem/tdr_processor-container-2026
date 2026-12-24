"""Chạy cả bộ kiểm trang dashboard_web/ bằng một lệnh, từ gốc repo:

    python -B tests/web/chay.py

Chạy lần lượt kiem.py rồi kiem_ba_trang.py. Thoát với mã 1 nếu có ca sai. Không ghi gì vào repo, không gọi ra ngoài máy.
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    bad = 0
    for name in ("kiem.py", "kiem_ba_trang.py"):
        print(f"== {name}", flush=True)
        bad += (
            subprocess.run(
                [sys.executable, "-B", str(HERE / name)], cwd=HERE
            ).returncode
            != 0
        )
    sys.exit(bool(bad))

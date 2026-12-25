"""Máy chủ thử cho dashboard_web/. Chỉ nghe trên máy này, không ghi gì vào repo, không gọi ra ngoài trừ chế độ http.

python -B may_chu.py [cổng] [mau | lon | kho | lo | http://127.0.0.1:CỔNG] [mo]
  mau   bốn chuyến mẫu (mặc định)
  lon   397 chuyến giả
  kho   như lon, thêm các ca khó
  lo    một lần nhập năm tệp: ba chuyến vào số liệu, hai báo cáo chưa vào
  http  chuyển /api/data sang máy chủ thật đang chạy trên máy này
Trang mới: /moi/   Trang cũ: /cu   Đổi tình trạng khi chạy: /thu?tt=ok | 503 | 401 | 500 | khongcalls | trong | hong | moi | cham

Dữ liệu trong du_lieu/ hoàn toàn tự tạo. lon và kho sinh từ du_lieu/du-lieu.js bằng du_lieu/sinh_lai.py.
"""

import gzip
import json
import sys
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]  # tests/web/ nằm ngay dưới gốc repo
DATA = HERE / "du_lieu"
TOKEN = "ma-thu"  # mã giả, chỉ dùng cho tình trạng 401


def big(hard):
    """397 chuyến giả, hoặc 398 chuyến có thêm các ca khó."""
    return json.loads(
        gzip.decompress(
            (DATA / ("kho.json.gz" if hard else "lon.json.gz")).read_bytes()
        ).decode("utf-8")
    )


def batch():
    """Lần nhập năm tệp: ba chuyến vào số liệu, trong đó một chuyến có ghi chú, và hai báo cáo chưa vào."""
    d = big(False)
    new = sorted(d["calls"], key=lambda c: c["atb"])[-3:]
    assert sum(bool(c["flags"]) for c in new) == 1
    held = [
        dict(
            ship=f"DEMO THU {k} · 26{k}0S",
            file=f"TDR_DEMO_THU_{k}.xlsx",
            reason=r,
            next="Mở Cần kiểm tra trong ứng dụng TDR để đối chiếu.",
        )
        for k, r in ((1, "Thiếu ATD"), (2, "Trùng số chuyến với báo cáo khác"))
    ]
    d["held"] = held
    d["lastBatch"] = dict(
        at=d["lastBatch"]["at"],
        processed=3,
        skipped=2,
        held=held,
        reports=[c["reportId"] for c in new],
    )
    return d


def source(kind):
    if kind == "lo":
        return batch()
    return (
        json.loads((DATA / "mau.json").read_text("utf-8"))
        if kind == "mau"
        else big(kind == "kho")
    )


class Page(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, kind="application/json; charset=utf-8"):
        body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s = self.server
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        if u.path == "/thu":
            s.state = q.get("tt", ["ok"])[0]
            s.count = 0
            return self.reply(200, "{}")
        if u.path == "/dem":
            return self.reply(200, json.dumps({"count": s.count}))
        if u.path == "/du-lieu-mau.json":
            return self.reply(200, json.dumps(s.data, ensure_ascii=False))
        if u.path == "/api/data":
            return self.data()
        if u.path == "/cu":
            return self.file(REPO / "dashboard.html")
        for head, folder in (
            ("/moi/", REPO / "dashboard_web"),
            ("/assets/", REPO / "assets"),
        ):
            if u.path.startswith(head):
                at = (folder / (u.path[len(head) :] or "index.html")).resolve()
                if folder.resolve() in at.parents and at.is_file():
                    return self.file(at)
        self.reply(404, "{}")

    def file(self, at):
        self.reply(
            200,
            at.read_bytes(),
            {
                ".html": "text/html; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".jpg": "image/jpeg",
            }.get(at.suffix, "application/octet-stream"),
        )

    def data(self):
        s = self.server
        s.count += 1
        if s.away:
            try:
                with urllib.request.urlopen(
                    urllib.request.Request(
                        s.away + "/api/data",
                        headers={
                            k: v for k, v in self.headers.items() if k == "X-API-Token"
                        },
                    ),
                    timeout=60,
                ) as r:
                    return self.reply(r.status, r.read())
            except urllib.error.HTTPError as e:
                return self.reply(e.code, e.read())
        if s.state == "503":
            return self.reply(
                503, '{"error":"Report update incomplete. Retry after processing."}'
            )
        if s.state == "500":
            return self.reply(500, "<h1>loi</h1>", "text/html")
        if s.state == "hong":
            return self.reply(200, '{"calls":[')
        if s.state == "401" and self.headers.get("X-API-Token") != TOKEN:
            return self.reply(401, '{"error":"Unauthorized"}')
        if s.state == "khongcalls":
            return self.reply(200, '{"vessels":[],"meta":{"kpiTarget":45}}')
        if s.state == "cham":
            time.sleep(2)
        d = dict(s.data)
        if s.state == "trong":
            d.update(calls=[], held=[], lastBatch=None)
        if s.state == "moi":  # máy chủ vừa nhận thêm một báo cáo
            c = dict(
                d["calls"][-1],
                id="them-1",
                reportId="them-1",
                name="TAU MOI NHAP",
                shipKey="TAU MOI NHAP",
                voyage="M99",
            )
            d["calls"] = d["calls"] + [c]
            d["lastBatch"] = dict(
                at=d["readAt"], processed=1, skipped=0, held=[], reports=["them-1"]
            )
        self.reply(200, json.dumps(d, ensure_ascii=False))


class Server(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True  # mặc định 5 chỗ chờ, mở nhiều trang cùng lúc sẽ rớt tệp


def serve(port, kind):
    s = Server(("127.0.0.1", port), Page)
    s.state = "ok"
    s.count = 0
    s.away = kind.rstrip("/") if kind.startswith("http") else ""
    s.data = None if s.away else source(kind)
    return s


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    kind = sys.argv[2] if len(sys.argv) > 2 else "mau"
    s = serve(port, kind)
    print(
        f"Trang mới: http://127.0.0.1:{port}/moi/   Nguồn: {kind}   Đóng cửa sổ này để dừng",
        flush=True,
    )
    if "mo" in sys.argv:
        import webbrowser

        webbrowser.open(f"http://127.0.0.1:{port}/moi/")
    s.serve_forever()

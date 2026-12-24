"""Kiểm hành vi dashboard_web/. Số đúng được tính lại ở đây bằng Python từ dữ liệu gốc, không dùng mã của trang.
python -B kiem.py [so | dieuhuong | tinhtrang | tieudiem]   Không ghi gì vào repo."""

import csv
import io
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright
from may_chu import serve, TOKEN, REPO

sys.stdout.reconfigure(encoding="utf-8")
SEVEN = ["GC01", "GC02", "GW01", "GW02", "GW03", "GW04", "GW05"]


def vn(x):
    return f"{x + 1e-09:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def num(t):
    return float(t.replace(".", "").replace(",", "."))


def whole(n):
    return f"{n:,}".replace(",", ".")


def total(a):
    return sum(x or 0 for x in a)


class Run:
    def __init__(self, p, kind):
        self.log = []
        self.s = serve(0, kind)
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.s.server_port}"
        self.b = p.chromium.launch(channel="msedge")
        self.new()

    def new(self, w=1366, h=768, tz="Asia/Ho_Chi_Minh", **kw):
        self.c = self.b.new_context(
            viewport={"width": w, "height": h},
            timezone_id=tz,
            locale="vi-VN",
            accept_downloads=True,
            **kw,
        )
        self.pg = self.c.new_page()
        self.pg.set_default_timeout(5000)
        self.pg.set_default_navigation_timeout(15000)
        self.errs = []
        self.away = []
        self.pg.on("pageerror", lambda e: self.errs.append(str(e)[:200]))
        self.pg.on(
            "request",
            lambda r: self.away.append(r.url)
            if not r.url.startswith((self.base, "blob:"))
            else None,
        )

    def go(self, q=""):
        self.pg.goto(f"{self.base}/moi/?{q}")
        self.pg.wait_for_function("NET.state!='load'", polling=50)

    def ok(self, what, good, more=""):
        self.log.append((bool(good), what, "" if good else str(more)[:400]))

    def text(self, sel):
        return self.pg.locator(sel).first.inner_text()

    def click(self, sel, n=0):
        self.pg.locator(sel).nth(n).click()
        self.pg.wait_for_timeout(40)

    def file(self):
        with self.pg.expect_download() as d:
            self.pg.locator("[data-act=export]").click()
        raw = Path(d.value.path()).read_bytes()
        self.raw = raw
        return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))

    def end(self):
        self.ok("không lỗi JavaScript", not self.errs, self.errs)
        self.ok("không gọi ra ngoài máy", not self.away, self.away)
        self.b.close()
        self.s.shutdown()
        return self.log


def qc_truth(calls):
    out = {k: dict(n=0, m=0, g=0, s=[0, 0, 0]) for k in SEVEN}
    used = held = 0
    for c in calls:
        if not c["qc"]:
            continue
        names = {q["crane"] for q in c["qc"]}
        own = {k: [0, 0, 0] for k in names}
        bad = (
            any(f["kind"] == "revision" for f in c["flags"])
            or not names <= set(SEVEN)
            or any(q["review"] or not q["gross"] for q in c["qc"])
            or any(
                d["crane"] not in names or d["group"] not in (1, 2, 3)
                for d in c["delays"]
            )
        )
        if not bad:
            for d in c["delays"]:
                own[d["crane"]][d["group"] - 1] += d["hours"]
            bad = any(q["gross"] - sum(own[q["crane"]]) <= 0 for q in c["qc"])
        if bad:
            held += 1
            continue
        used += 1
        for q in c["qc"]:
            t = out[q["crane"]]
            t["n"] += 1
            t["m"] += q["conts"]
            t["g"] += q["gross"]
            for i in range(3):
                t["s"][i] += own[q["crane"]][i]
    return out, used, held


def figures(kind):
    def work(p):
        r = Run(p, kind)
        D = r.s.data
        C = D["calls"]
        pg = r.pg
        K = D["kpi"]
        good = [c for c in C if c["nmph"] is not None]
        low = [c for c in good if c["nmph"] < K]
        r.go()
        k = pg.locator(".kpi").all_inner_texts()
        breaks = [b for c in C for b in c["breaks"]]
        stay = [c for c in C if not any(f["kind"] == "date" for f in c["flags"])]
        r.ok("số chuyến", whole(len(C)) in k[0], k[0])
        r.ok(
            "TEU, container",
            whole(total(c["teu"] for c in C)) in k[1]
            and (
                whole(total(c["conts"] for c in C)) in k[1]
                or (kind == "kho" and "Tạm tính" in k[1])
            ),
            k[1],
        )
        r.ok(
            "năng suất TB, số chuyến dưới KPI",
            vn(sum(c["nmph"] for c in good) / len(good)) in k[2]
            and f"{len(low)} chuyến dưới" in k[2],
            k[2],
        )
        r.ok(
            "giờ nằm cầu TB", vn(sum(c["stay"] for c in stay) / len(stay)) in k[3], k[3]
        )
        r.ok(
            "giờ cả tàu ngưng, % do cảng",
            vn(total(b["hours"] for b in breaks)) in k[4]
            and f"{round(total(b['hours'] for b in breaks if b['group'] == 1) / total(b['hours'] for b in breaks) * 100)}%"
            in k[4],
            k[4],
        )
        keys = {
            next((f["group"] for f in c["flags"] if f.get("group")), c["id"])
            for c in C
            if c["flags"]
        }
        n = len(keys) + len(D["held"])
        r.ok(
            "số chuyến cần kiểm tra = báo cáo giữ lại + ghi chú",
            f"Tất cả cần kiểm tra ({n})" in r.text(".checks"),
            r.text(".checks"),
        )
        r.click(".checks [data-act=todo]")
        r.ok(
            "danh sách kiểm tra đủ dòng",
            pg.locator(".drawer .item").count() == n,
            pg.locator(".drawer .item").count(),
        )
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(80)
        r.click("[data-act=low]")
        f = r.file()
        r.ok("lọc dưới KPI: tệp đúng số chuyến", len(f) - 1 == len(low), len(f) - 1)
        # B3: xếp cả tập rồi mới chia trang
        r.go("tab=vessels")
        r.click("th [data-sort=nmph]")
        f = r.file()[1:]
        seq = [x[7] for x in f]
        nums = [float(x) for x in seq if x]
        blank = len(seq) - len(nums)
        r.ok(
            "B3 bấm Moves/giờ lần đầu: thấp trước",
            nums == sorted(c["nmph"] for c in good) and "nmph.asc" in pg.url,
            seq[:3],
        )
        r.ok(
            "B3 thiếu số xếp sau",
            all(not x for x in seq[len(nums) :]) and blank == len(C) - len(good),
            blank,
        )
        first = pg.locator("tbody tr").first.inner_text().split("\t")
        r.ok(
            "B3 dòng đầu trên trang = dòng đầu trong tệp",
            first[0].strip() == f[0][0] and first[1].strip() == f[0][1],
            first,
        )
        r.click("th [data-sort=nmph]")
        seq = [x[7] for x in r.file()[1:]]
        r.ok(
            "B3 bấm lần hai: cao trước, thiếu số vẫn sau",
            [float(x) for x in seq if x]
            == sorted((c["nmph"] for c in good), reverse=True)
            and all(not x for x in seq[len(good) :]),
            seq[:3],
        )
        r.ok("aria-sort", pg.locator("th[aria-sort=descending]").count() == 1)
        for key, col in (("atb", None), ("stay", 6), ("teu", 9)):
            r.go(f"tab=vessels&sort={key}.asc")
            f = r.file()[1:]
            got = (
                [datetime.strptime(x[4], "%d/%m/%Y %H:%M") for x in f]
                if key == "atb"
                else [float(x[col]) for x in f]
            )
            r.ok(f"B3 xếp theo {key}", got == sorted(got))
        # B4: cột mới ở cuối, giữ số gốc
        by = {(c["name"], c["voyage"], c["atb"][:16]): c for c in C}
        r.go("tab=vessels")
        f = r.file()
        head = f[0]
        r.ok(
            "B4 11 cột cũ giữ chỗ, 8 cột mới ở cuối",
            head[:11]
            == [
                "Tau",
                "Chuyen",
                "Hang tau",
                "Cau ben",
                "ATB",
                "ATD",
                "Gio nam cau",
                "Moves/gio",
                "Container",
                "TEU",
                "Ghi chu",
            ]
            and len(head) == 19,
            head,
        )
        wrong = []

        def work(c, k):
            return sum(c["cargo"][k]["full"]) + sum(c["cargo"][k]["empty"])

        def val(x):
            return None if x == "" else float(x)

        for x in f[1:]:
            c = (
                by[
                    (
                        x[0],
                        x[1],
                        datetime.strptime(x[4], "%d/%m/%Y %H:%M").strftime(
                            "%Y-%m-%dT%H:%M"
                        ),
                    )
                ]
                if kind != "kho"
                else next(
                    c
                    for c in C
                    if c["name"] == x[0]
                    and c["voyage"] == x[1]
                    and c["atb"][:16]
                    == datetime.strptime(x[4], "%d/%m/%Y %H:%M").strftime(
                        "%Y-%m-%dT%H:%M"
                    )
                    and str(c["stay"]) == x[6].removesuffix(".0")
                )
                if x[6]
                else None
            )
            if not c:
                wrong.append(x[:2])
                continue
            fits = (
                c["cargo"]
                and sum(work(c, k) for k in ("dis", "load", "shift")) == c["conts"]
            )
            want = [
                c["gross"],
                c["net"],
                c["vmph"],
                c["gmph"],
                *(
                    [work(c, k) for k in ("dis", "load", "shift")]
                    if fits
                    else [None] * 3
                ),
                c["craneCount"],
            ]
            if [val(v) for v in x[11:]] != want:
                wrong.append((x[0], x[11:], want))
            if any(v is None for v in want) and not x[10]:
                wrong.append(("thiếu lý do", x[0]))
        r.ok("B4 giá trị gốc, ô trống có lý do", not wrong, wrong[:2])
        r.ok("B4 tệp có BOM để Excel đọc tiếng Việt", r.raw[:3] == b"\xef\xbb\xbf")
        # QC
        r.go("tab=cranes")
        T, used, held = qc_truth(C)
        rows = pg.locator(".qcPanel").first.locator("tbody tr")
        r.ok(
            "đúng 7 cẩu, đúng thứ tự",
            [rows.nth(i).get_attribute("data-crane") for i in range(rows.count())]
            == SEVEN,
        )
        for i, k in enumerate(SEVEN):
            t = T[k]
            cell = [
                x.split("\n")[0].strip()
                for x in rows.nth(i).locator("td").all_inner_texts()
            ]
            if not t["n"]:
                r.ok(
                    f"{k} không có chuyến đủ số: không ghi 0",
                    len(cell) == 2 and "chuyến" in cell[1],
                    cell,
                )
                continue
            a, load, b = t["s"]
            g = t["g"]
            want = [
                t["n"],
                t["m"],
                g,
                a,
                load,
                b,
                g - load - b,
                g - a - load - b,
                t["m"] / g,
                t["m"] / (g - load - b),
                t["m"] / (g - a - load - b),
            ]
            r.ok(
                f"{k} khớp",
                all(abs(num(x) - y) < 0.11 for x, y in zip(cell[1:], want)),
                (cell, want),
            )
        r.ok(
            "QC: tổng chuyến, moves",
            f"{whole(used)} chuyến" in r.text(".qcInfo")
            and whole(sum(t["m"] for t in T.values())) in r.text(".qcInfo"),
            r.text(".qcInfo"),
        )
        f = r.file()[1:]
        r.ok(
            "QC: tệp = tổng",
            sum(int(x[4]) for x in f if x[4] and not x[14])
            == sum(t["m"] for t in T.values()),
        )
        if kind == "mau":
            r.ok(
                "mẫu bốn chuyến: 2 chuyến, 200 moves",
                "2 chuyến" in r.text(".qcInfo") and "200 moves" in r.text(".qcInfo"),
            )
        if kind == "kho":
            r.ok(
                "mã GG02 không thành cẩu thứ tám",
                pg.locator("[data-crane=GG02]").count() == 0,
            )
        # Ngưng
        r.go("tab=delays")
        s = [
            total(b["hours"] for b in breaks if b["group"] == g) for g in (1, 2, 3)
        ] + [total(b["hours"] for b in breaks if not b["group"])]
        box = [
            num(x.split()[0])
            for x in pg.locator(".shipPanel .qcStopsSummary b").all_inner_texts()
        ]
        r.ok(
            "cả tàu ngưng theo nhóm",
            all(abs(a - b) < 0.06 for a, b in zip(box, s)),
            (box, s),
        )
        f = r.file()[1:]
        r.ok(
            "tệp ngưng: dòng tàu và dòng cẩu",
            len(f) == len(breaks) + sum(len(c["delays"]) for c in C)
            and sum(x[3] == "Ca tau" for x in f) == len(breaks),
            len(f),
        )
        rank = sorted(
            ((c["stop"], c["name"], c["voyage"]) for c in C if c["stop"]),
            key=lambda x: -x[0],
        )
        got = [
            [t.strip() for t in x.split("\t")]
            for x in pg.locator(".rank tbody tr").all_inner_texts()
        ]
        r.ok(
            "B3 tàu ngưng nhiều nhất theo giờ cả tàu",
            [num(x[-1].split("\n")[0]) for x in got]
            == [num(vn(x[0])) for x in rank[:10]],
            got[:2],
        )
        r.click(".cranes [data-crane=GW02]")
        d = {}
        [
            d.__setitem__(c["id"], d.get(c["id"], 0) + x["hours"])
            for c in C
            for x in c["delays"]
            if x["crane"] == "GW02"
        ]
        got = [
            num(x.split("\t")[-1].split("\n")[0])
            for x in pg.locator(".rank tbody tr").all_inner_texts()
        ]
        want = sorted(d.values(), reverse=True)[:10]
        r.ok(
            "B3 lọc GW02: chỉ giờ GW02, ghi rõ phạm vi",
            all(abs(a - b) < 0.06 for a, b in zip(got, want))
            and len(got) == len(want)
            and "Chỉ giờ của GW02" in r.text(".rank")
            and pg.locator(".shipPanel").count() == 0,
            (got, want),
        )
        # B10
        for c in (
            C
            if kind == "mau"
            else C[-3:]
            + [c for c in C if not c["cargo"]]
            + [
                c
                for c in C
                if c["cargo"]
                and sum(work(c, k) for k in ("dis", "load", "shift")) != c["conts"]
            ]
        ):
            r.go(f"open={c['id']}")
            t = r.text(".drawer")
            m = c["cargo"] and sum(work(c, k) for k in ("dis", "load", "shift"))
            r.ok(
                f"B10 hàng hóa {c['id']}",
                "không có bảng hàng hóa" in t
                if not c["cargo"]
                else (
                    f"cộng {whole(m)} container, tổng trên báo cáo {whole(c['conts'])}"
                    in t
                )
                == (m != c["conts"])
                and "Đảo chuyển\t" in t,
                t[-300:],
            )
        return r.end()

    return work


def navigation(p):
    r = Run(p, "lon")
    pg = r.pg
    C = r.s.data["calls"]
    r.go("tab=vessels")
    pg.locator(".find").type("pacific hópe".replace("ó", "o"))
    pg.wait_for_timeout(60)
    want = sum("PACIFIC HOPE" in c["name"] for c in C)
    r.ok(
        "tìm tàu, gõ liền không mất chữ",
        pg.locator(".find").input_value() == "pacific hope"
        and f"{want} chuyến" in r.text(".phead .cnt"),
        r.text(".phead .cnt"),
    )
    r.ok("tệp = số đang thấy", len(r.file()) - 1 == want)
    r.click("[data-pg='1']")
    r.click("th [data-sort=teu]")
    r.ok(
        "xếp lại thì về trang 1",
        "p=" not in pg.url and "sort=teu.asc" in pg.url,
        pg.url,
    )
    r.click("[data-pg='1']")
    pg.set_viewport_size({"width": 1366, "height": 300})
    pg.evaluate("scrollTo(0,60)")
    pg.locator("tbody tr").nth(3).click()
    pg.wait_for_timeout(60)
    r.ok(
        "mở chi tiết, nút Quay lại có tiêu điểm",
        "open=" in pg.url
        and pg.evaluate("document.activeElement.textContent") == "Quay lại",
    )
    r.ok(
        "phần sau bị khóa khi mở chi tiết",
        pg.evaluate("document.querySelector('.app').inert"),
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(120)
    st = pg.evaluate(
        "[scrollY,document.activeElement===document.querySelectorAll('tbody tr')[3],document.querySelector('.find').value]"
    )
    r.ok(
        "đóng: giữ tìm kiếm, thứ tự, trang, chỗ cuộn, dòng đang chọn",
        st == [60, True, "pacific hope"]
        and "p=2" in pg.url
        and "sort=teu.asc" in pg.url,
        (st, pg.url),
    )
    pg.reload()
    pg.wait_for_function("NET.state=='ok'")
    r.ok(
        "F5 giữ nguyên bộ lọc",
        pg.locator(".find").input_value() == "pacific hope"
        and "Trang 2/" in r.text(".more"),
    )
    r.go("")
    r.click("nav.side [data-go=cranes]")
    r.click(".cranes [data-crane=GW03]")
    r.click(".qcPanel [data-go=delays]")
    r.ok(
        "sang Ngưng làm hàng vẫn GW03",
        "tab=delays" in pg.url and "crane=GW03" in pg.url,
    )
    pg.go_back()
    pg.wait_for_timeout(80)
    r.ok(
        "Back về Năng suất QC, vẫn GW03",
        r.text("h1") == "Năng suất QC" and "crane=GW03" in pg.url,
    )
    pg.go_back()
    pg.wait_for_timeout(80)
    r.ok("Back nữa: cả 7 cẩu", "crane=" not in pg.url, pg.url)
    pg.go_forward()
    pg.wait_for_timeout(80)
    r.ok("Forward: GW03", "crane=GW03" in pg.url)
    r.go("")
    r.click(".need")
    r.click(".drawer .item")
    r.ok(
        "từ danh sách kiểm tra mở chuyến",
        "Chi tiết" in (pg.locator(".drawer").get_attribute("aria-label") or ""),
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r.ok(
        "đóng chuyến: về lại danh sách kiểm tra",
        pg.locator(".drawer").get_attribute("aria-label") == "Tất cả cần kiểm tra",
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r.ok(
        "đóng tiếp: về trang, tiêu điểm ở nút kiểm tra",
        pg.locator(".drawer").count() == 0
        and pg.evaluate("document.activeElement.className") == "need",
    )
    r.go("open=r390")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(80)
    r.ok(
        "mở từ liên kết đã lưu rồi đóng: ở lại trang",
        pg.locator(".drawer").count() == 0
        and "open" not in pg.url
        and "/moi/" in pg.url,
    )
    r.go("open=khongco")
    r.ok(
        "liên kết tới chuyến không còn: nói rõ",
        "không còn trong số liệu" in r.text(".drawer"),
    )
    for old, title in (
        ("operators", "Năng suất QC"),
        ("delays", "Ngưng làm hàng"),
        ("vessels", "Tàu"),
    ):
        r.go(f"tab={old}&from=2026-06-01&op=LNB")
        r.ok(
            f"liên kết cũ {old}",
            r.text("h1") == title
            and pg.locator("[data-f=from]").input_value() == "2026-06-01"
            and pg.locator("[data-f=op]").input_value() == "LNB",
        )
    r.go("vessel=demo%20lotus")
    r.ok(
        "liên kết cũ theo tên tàu",
        f"{sum(c['name'] == 'DEMO LOTUS' for c in C)} chuyến" in r.text(".say"),
        r.text(".say"),
    )
    r.go("op=HANGLA")
    r.ok(
        "hãng không còn trong số liệu: hiện rõ bộ lọc, có Xóa lọc",
        pg.locator("[data-f=op]").input_value() == "HANGLA"
        and "0 chuyến" in r.text(".say")
        and pg.locator("[data-act=export]").is_disabled()
        and "NaN" not in r.text("main"),
    )
    r.click(".say [data-act=clear]")
    r.ok("Xóa lọc", "397 chuyến" in r.text(".say"))
    r.go("tab=cranes&crane=GG02")
    r.ok(
        "mã cẩu lạ trên địa chỉ: về cả 7 cẩu",
        r.text(".cranes [aria-pressed=true]") == "Cả 7 cẩu",
    )
    # ngày
    r.go("tab=vessels")
    a = "2026-05-01"
    pg.locator("[data-f=from]").fill(a)
    pg.wait_for_timeout(80)
    want = sum(c["atb"][:10] >= a for c in C)
    r.ok(
        "chọn ngày: lọc theo ngày ATB giờ Việt Nam",
        f"{want} chuyến" in r.text(".say"),
        r.text(".say"),
    )

    def keys(
        q,
    ):  # dạng ngày của Windows trên máy này để tháng bằng chữ, nên đặt từng đoạn bằng phím mũi tên
        r.go(q)
        pg.locator("[data-f=from]").click(position={"x": 14, "y": 16})
        for k in (
            ["ArrowUp"] * 5
            + ["ArrowRight"]
            + ["ArrowUp"] * 5
            + ["ArrowRight", "ArrowUp", "ArrowLeft", "ArrowUp"]
        ):
            pg.keyboard.press(k)
            pg.wait_for_timeout(50)
        return pg.locator("[data-f=from]").input_value()

    v = keys("tab=vessels")
    r.ok(
        "đặt ngày bằng bàn phím không bị ngắt giữa chừng",
        v[4:] == "-06-05" and "from=" not in pg.url,
        (v, pg.url),
    )
    pg.wait_for_timeout(1700)
    r.ok("dừng tay thì lọc theo ngày đó", f"from={v}" in pg.url, pg.url)
    pg.keyboard.press("ArrowUp")
    r.ok(
        "R10 dừng tay rồi gõ tiếp: vẫn ở đúng đoạn tháng",
        pg.locator("[data-f=from]").input_value()[5:] == "07-05",
        pg.locator("[data-f=from]").input_value(),
    )
    r.ok(
        "R10 trang vẽ lại quanh ô ngày vẫn đúng thứ tự",
        pg.evaluate(
            "(()=>{const a=document.querySelector('.app').outerHTML;document.activeElement.blur();render();return a.replace(/ value=\"[^\"]*\"/g,'')===document.querySelector('.app').outerHTML.replace(/ value=\"[^\"]*\"/g,'')})()"
        ),
    )
    v = keys("tab=vessels")
    pg.locator("[data-f=from]").evaluate(
        "(b,v)=>{b.value=v;b.dispatchEvent(new Event('change',{bubbles:true}))}",
        "2026-06-05",
    )
    f = r.file()
    want = sum(c["atb"][:10] >= "2026-06-05" for c in C)
    r.ok(
        "đặt ngày rồi bấm Tải về ngay: tệp theo ngày vừa đặt",
        len(f) - 1 == want < 397,
        (len(f) - 1, want),
    )
    pg.set_viewport_size(
        {"width": 1366, "height": 768}
    )  # Các điểm người rà độc lập nêu
    r.go("tab=vessels")
    pg.locator("tbody tr").nth(2).dblclick()
    pg.wait_for_timeout(150)
    r.ok("R1 nhấp đúp: chi tiết vẫn mở", pg.locator(".drawer").count() == 1)
    pg.wait_for_timeout(500)
    pg.locator(".veil").click(position={"x": 200, "y": 400})
    pg.wait_for_timeout(120)
    r.ok("bấm ra ngoài thì đóng", pg.locator(".drawer").count() == 0)
    r.click("[data-act=kpi]")
    pg.go_back()
    pg.wait_for_timeout(100)
    r.ok(
        "R7 Back khi mở ô KPI: chỉ đóng ô",
        pg.locator(".drawer").count() == 0
        and "tab=vessels" in pg.url
        and r.text("h1") == "Tàu",
    )
    r.go("tab=vessels&from=2026-05-05&to=2026-06-06")
    r.ok(
        "R9 ngày tự đặt: danh sách ghi Tự chọn ngày",
        pg.locator("[data-span] option:checked").inner_text() == "Tự chọn ngày",
    )
    pg.locator("[data-span]").select_option("")
    pg.wait_for_timeout(60)
    r.ok(
        "R9 chọn Mọi thời gian thì bỏ lọc ngày",
        "from" not in pg.url and "to=" not in pg.url and "397 chuyến" in r.text(".say"),
    )
    pg.locator("[data-span]").select_option("month")
    pg.wait_for_timeout(60)
    r.ok(
        "R9 chọn Tháng này hiện Tháng này (tháng 7 trùng đầu quý)",
        pg.locator("[data-span] option:checked").inner_text() == "Tháng này",
    )
    r.go("tab=vessels")
    pg.evaluate("scrollTo(0,150)")
    pg.wait_for_timeout(250)
    pg.reload()
    pg.wait_for_function("NET.state=='ok'")
    pg.wait_for_timeout(80)
    r.ok("R11 F5 giữ chỗ cuộn", pg.evaluate("scrollY") == 150, pg.evaluate("scrollY"))
    pg.goto(r.base + "/dem")
    pg.go_back()
    pg.wait_for_function("NET.state=='ok'")
    pg.wait_for_timeout(80)
    r.ok(
        "R11 sang trang khác rồi Back: giữ chỗ cuộn",
        pg.evaluate("scrollY") == 150,
        pg.evaluate("scrollY"),
    )
    # KPI
    r.go("tab=vessels")
    r.click("[data-act=kpi]")
    pg.mouse.move(1200, 120)
    pg.mouse.wheel(0, 300)
    r.ok("lăn chuột không đổi KPI", pg.locator("#kpiBox").input_value() == "45")
    pg.locator("#kpiBox").fill("abc")
    pg.keyboard.press("Enter")
    r.ok(
        "số KPI sai: báo, giữ mức cũ",
        "Nhập số từ" in r.text(".kpiSet") and pg.evaluate("kpi()") == 45,
    )
    pg.locator("#kpiBox").fill("50,5")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(60)
    r.ok(
        "đổi KPI 50,5: hiện cạnh kết quả",
        "KPI 50,5" in r.text(".level") and pg.locator(".drawer").count() == 0,
    )
    r.go("")
    r.ok(
        "KPI giữ sau khi mở lại, đếm lại số chuyến",
        f"{sum(c['nmph'] < 50.5 for c in C)} chuyến dưới KPI 50,5" in r.text(".kpis"),
    )
    r.click("[data-act=kpi]")
    r.click("[data-act=kpibase]")
    r.ok(
        "về mức chung",
        "KPI 45 " in r.text(".level")
        and pg.evaluate("localStorage.tdr_kpi_target") is None,
    )
    # ngôn ngữ, nền, điện thoại
    r.go("tab=vessels")
    r.click("[data-lang=en]")
    r.ok(
        "đổi sang EN chạy thật",
        r.text("h1") == "Vessels"
        and pg.evaluate("document.documentElement.lang") == "en",
    )
    f = r.file()
    r.ok(
        "tệp tải về không đổi theo ngôn ngữ",
        f[0][0] == "Tau" and "giờ" in " ".join(x[10] for x in f),
    )
    r.click("[data-lang=vi]")
    r.click("[data-act=theme]")
    pg.reload()
    pg.wait_for_function("NET.state=='ok'")
    r.ok(
        "nền tối được nhớ",
        pg.evaluate("document.documentElement.dataset.theme") == "dark",
        pg.evaluate("[S.theme,localStorage.tdr_web_theme]"),
    )
    pg.evaluate("localStorage.clear()")
    r.go("tab=vessels")
    pg.locator("tbody tr").first.focus()
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(60)
    r.ok("Enter trên dòng mở chi tiết", pg.locator(".drawer").count() == 1)
    r.go("tab=cranes&crane=GW03")
    r.click("[data-by=quarter]")
    pg.locator(".plot").focus()
    pg.keyboard.press("ArrowLeft")
    r.ok("biểu đồ đọc được bằng phím", "Quý" in r.text(".tip"))
    r.click(".cranes [data-crane='']")
    r.click(".qcPanel tbody tr[data-crane=GW05]")
    r.ok(
        "bấm dòng cẩu trong bảng so sánh",
        "crane=GW05" in pg.url and pg.evaluate("scrollY") == 0,
    )
    errs, away = r.errs, r.away
    r.new(390, 844, is_mobile=True, has_touch=True)
    r.go("tab=vessels")
    pg = r.pg
    pg.locator("[data-order]").select_option("nmph.asc")
    pg.wait_for_timeout(60)
    r.ok(
        "điện thoại xếp được thứ tự",
        vn(min(c["nmph"] for c in C)) in r.text(".cards .card"),
    )
    r.click("[data-act=scope]")
    pg.locator("[data-f=berth]").select_option("B-02")
    pg.wait_for_timeout(60)
    r.ok("điện thoại lọc được", "berth=B-02" in pg.url)
    r.click("[data-pg='1']")
    r.ok(
        "R11 điện thoại sang trang: thấy dòng đầu",
        0
        <= pg.evaluate(
            "document.querySelector('.cards .card').getBoundingClientRect().top"
        )
        < 400,
    )
    r.click(".bottom [data-go=more]")
    r.click("[data-lang=en]", 1)
    r.ok("điện thoại đổi được ngôn ngữ", r.text("h1") == "More")
    r.errs += errs
    r.away += away
    errs, away = r.errs, r.away
    r.new(tz="America/New_York")
    r.go("from=2026-07-18&to=2026-07-18")
    n = sum(c["atb"][:10] == "2026-07-18" for c in C)
    r.ok(
        "máy đặt múi giờ khác: ngày ATB không lệch",
        n > 0 and f"{n} chuyến" in r.text(".say"),
        r.text(".say"),
    )
    r.errs += errs
    r.away += away
    return r.end()


def states(p):
    r = Run(p, "lon")
    pg = r.pg
    s = r.s
    fast = "const RETRY_MS = 10000, REFRESH_MS = 30000"
    js = (REPO / "dashboard_web" / "connection.js").read_text("utf-8")
    assert fast in js

    def quick(ctx):
        ctx.route(
            "**/connection.js",
            lambda x: x.fulfill(
                body=js.replace(fast, "const RETRY_MS = 500, REFRESH_MS = 700"),
                content_type="text/javascript; charset=utf-8",
            ),
        )  # rút ngắn nhịp để kiểm, mã còn lại giữ nguyên

    quick(r.c)
    s.state = "503"
    r.go("tab=vessels&op=LNB&sort=nmph.asc")
    r.ok(
        "503 lúc mở: nói đang nhập, không hiện số",
        "Đang nhập báo cáo tàu" in r.text("main")
        and pg.locator("tbody tr").count() == 0,
    )
    s.state = "ok"
    pg.wait_for_function("NET.state=='ok'")
    pg.wait_for_timeout(50)
    r.ok(
        "503 xong tự mở, giữ bộ lọc và thứ tự",
        "op=LNB" in pg.url
        and "sort=nmph.asc" in pg.url
        and pg.locator("tbody tr").count() == 20,
    )
    pg.evaluate("scrollTo(0,120)")
    pg.locator("tbody tr").nth(4).focus()
    s.state = "503"
    pg.wait_for_function("NET.state=='busy'")
    pg.wait_for_timeout(50)
    r.ok(
        "503 khi đang xem: giữ số cũ, nói rõ, khóa Tải về",
        "Đang hiện số của lần đọc được gần nhất" in r.text(".stale")
        and "Lần đọc được gần nhất" in r.text("#stamp")
        and pg.locator("[data-act=export]").is_disabled()
        and pg.locator("tbody tr").count() == 20,
    )
    r.ok(
        "503 khi đang xem: không mất dòng đang chọn",
        pg.evaluate(
            "document.activeElement===document.querySelectorAll('tbody tr')[4]"
        ),
    )
    s.state = "ok"
    pg.wait_for_function("NET.state=='ok'")
    pg.wait_for_timeout(50)
    r.ok(
        "có lại thì gỡ báo",
        pg.locator(".stale").count() == 0
        and not pg.locator("[data-act=export]").is_disabled(),
    )
    for t in ("500", "hong"):
        s.state = t
        pg.wait_for_function("NET.state=='down'")
        pg.wait_for_timeout(50)
        r.ok(f"lỗi {t} khi đang xem: báo số cũ", pg.locator(".stale").count() == 1)
        s.state = "ok"
        pg.wait_for_function("NET.state=='ok'")
    r.go("")
    r.click("tbody tr", 2)
    s.state = "moi"
    pg.wait_for_function("NET.data.calls.length==398")
    pg.wait_for_timeout(50)
    r.ok(
        "có báo cáo mới khi đang mở chi tiết: chi tiết vẫn mở",
        pg.locator(".drawer").count() == 1,
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r.ok(
        "báo cáo vừa nhập hiện đúng tàu",
        "TAU MOI NHAP" in r.text(".batch") and "398" in r.text(".kpis"),
    )
    s.state = "ok"
    pg.wait_for_function("NET.data.calls.length==397")
    r.go("tab=vessels")
    pg.locator("[data-f=op]").focus()
    pg.keyboard.press("ArrowDown")
    pg.wait_for_timeout(100)
    pg.evaluate("window.old=document.querySelector('tbody')")
    s.state = "moi"
    pg.wait_for_function("NET.data.calls.length==398")
    r.ok("đang dùng ô lọc: chưa vẽ lại", pg.evaluate("old.isConnected"))
    pg.locator("h1").click()
    pg.evaluate("document.activeElement.blur()")
    pg.wait_for_timeout(1300)
    r.ok("buông ô lọc: số mới hiện", not pg.evaluate("old.isConnected"))
    s.state = "ok"
    r.go("")
    pg.evaluate("window.old=document.querySelector('tbody')")
    n = s.count
    pg.wait_for_timeout(1700)
    r.ok(
        "đọc ngầm số không đổi: không vẽ lại trang",
        s.count > n and pg.evaluate("old.isConnected"),
    )
    r.click("[data-act=refresh]")
    pg.wait_for_timeout(150)
    r.ok(
        "Làm mới có phản hồi",
        r.text("[data-act=refresh]") == "Đã đọc lại",
        r.text("[data-act=refresh]"),
    )
    s.state = "401"
    pg.wait_for_function("NET.state=='locked'")
    pg.wait_for_timeout(50)
    r.ok(
        "401: ẩn hết số, dừng tải về",
        pg.locator("tbody tr").count() == 0
        and pg.locator("[data-act=export]").is_disabled()
        and "DEMO" not in r.text("#root"),
    )
    n = s.count
    pg.wait_for_timeout(900)
    r.ok("401: không tự gọi tiếp", s.count == n)
    pg.locator(".keyForm input").fill("sai")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(250)
    r.ok(
        "mã sai: nói rõ, không giữ mã",
        "Mã không đúng" in r.text("main")
        and pg.evaluate("localStorage.tdr_api_token") is None,
    )
    pg.locator(".keyForm input").fill(TOKEN)
    pg.keyboard.press("Enter")
    pg.wait_for_function("NET.state=='ok'")
    pg.wait_for_timeout(50)
    r.ok(
        "mã đúng: mở số liệu, mã không lên địa chỉ",
        pg.locator("tbody tr").count() == 12 and TOKEN not in pg.url,
    )
    pg.evaluate("localStorage.clear()")
    r.go(f"tab=vessels&token={TOKEN}")
    r.ok(
        "liên kết có mã: dùng rồi gỡ khỏi địa chỉ",
        NETok(pg) and "token" not in pg.url and "tab=vessels" in pg.url,
        pg.url,
    )
    s.state = "khongcalls"
    r.go("")
    r.ok(
        "máy chủ chưa có calls: nói rõ, không có số giả",
        "Chưa có số liệu từng chuyến" in r.text("main")
        and pg.locator(".kpi").count() == 0,
    )
    s.state = "trong"
    r.go("")
    r.ok(
        "kho trống: chỉ cách nhập",
        "Chưa có báo cáo tàu nào" in r.text("main") and pg.locator(".kpi").count() == 0,
    )
    s.state = "ok"
    bad = dict(r.s.data)
    hard = json.loads(json.dumps(bad["calls"][0]))
    hard.update(
        id='x"><img src=x onerror=boom()>',
        reportId="x",
        name="<b>TAU</b> 'A'",
        voyage="=1+1",
        op="<i>",
        atb="2026-07-22T01:00:00",
        stay=None,
        gross=None,
        net=-2,
        nmph=None,
        vmph=-1.25,
        gmph=None,
        conts=None,
        teu=None,
        craneCount=None,
        breaks=None,
        cargo=None,
        qc=[],
        delays=[],
        atd=None,
        flags=[dict(kind="break", text="<u>x</u>", detail="Giờ Net âm")],
    )
    no = dict(hard, id="y", atb=None, name="KHONG ATB")
    keep = s.data
    s.data = dict(bad, calls=bad["calls"] + [hard, no], lastBatch=None)
    r.go("tab=vessels")
    t = r.text("tbody tr")
    r.ok(
        "trường thiếu: không NaN, không ghi 0",
        "NaN" not in t and "null" not in t and "Chưa" in t,
        t,
    )
    r.ok(
        "chữ lạ trong báo cáo không chạy thành mã",
        pg.locator("tbody b b, tbody img").count() == 0 and "<b>TAU</b>" in t,
    )
    f = r.file()
    x = f[1]
    r.ok(
        "tệp: công thức bị chặn, số âm vẫn là số, ô thiếu để trống",
        x[1] == "'=1+1"
        and x[12] == "-2"
        and x[13] == "-1.25"
        and x[7] == ""
        and x[6] == ""
        and x[11] == ""
        and "Thiếu giờ nằm cầu" in x[10],
        x,
    )
    r.click("tbody tr")
    t = r.text(".drawer")
    r.ok(
        "chi tiết chuyến thiếu số vẫn mở",
        "TAU" in t and "NaN" not in t and "Chưa đọc được bảng Break Time" in t,
        t[:200],
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    for q in ("", "tab=cranes", "tab=delays"):
        r.go(q)
        r.ok(
            f"trang {q or 'tổng quan'} chịu được dữ liệu thiếu",
            "NaN" not in r.text("main") and pg.locator("h1").count() == 1,
        )
    r.go("")
    r.ok(
        "chưa có lần nhập gần nhất: nói rõ",
        "Chưa có thông tin lần nhập gần nhất" in r.text(".batch"),
    )
    r.click(".need")
    r.ok(
        "chuyến thiếu ATB vào danh sách kiểm tra, không biến mất",
        "KHONG ATB" in r.text(".drawer"),
    )
    s.data = dict(keep, lastBatch=None)
    r.go("tab=vessels")
    s.state = "cham"
    pg.evaluate("load()")
    pg.wait_for_timeout(100)
    r.click("[data-act=refresh]")
    r.ok(
        "R6 bấm Làm mới khi đang đọc ngầm: có phản hồi",
        r.text("[data-act=refresh]") == "Đang đọc",
        r.text("[data-act=refresh]"),
    )
    pg.wait_for_function(
        "document.querySelector('[data-act=refresh]').textContent=='Đã đọc lại'"
    )
    r.ok("R6 xong thì báo", True)
    s.state = "ok"
    lab = json.loads(json.dumps(keep["calls"][:4]))
    a, b, c, d = lab
    [x.update(op="THU", flags=[], wait=None) for x in lab]
    a.update(teu=None, conts=None)
    a["breaks"] = [
        dict(
            side="dis",
            hours=None,
            outside=0,
            group=1,
            kind="Sự cố cẩu QC",
            basis="code",
            **{"from": a["atb"], "to": None},
        )
    ]
    a["stop"] = None
    b.update(breaks=None, stop=1.0)
    b["cargo"]["shift"] = dict(full=[None, 0, 0], empty=[0, 0, 0])
    c.update(qc=[], delays=[], qcIssue="empty", craneCount=None)
    d["flags"] = [
        dict(kind="net", text="Ghi chú một", detail="a"),
        dict(kind="date", text="Ghi chú hai", detail="b"),
        dict(kind="net", text="Ghi chú ba", detail="c"),
    ]
    d["delays"] = [
        dict(crane=d["qc"][0]["crane"], group=1, hours=None, kind="Kẹt khóa xoay")
    ]
    s.data = dict(keep, calls=lab, held=[], lastBatch=None)
    r.go("vessel=" + a["name"].replace(" ", "%20"))
    k = pg.locator(".kpi").all_inner_texts()
    r.ok(
        "R3 thiếu số lượng: không ghi 0 TEU",
        "0 TEU" not in k[1] and "Chưa có" in k[1],
        k[1],
    )
    r.ok(
        "R2 giờ ngưng thiếu: không ghi 0,0 giờ",
        "0,0" not in k[4] and "thiếu giờ" in k[4],
        k[4],
    )
    r.go("tab=delays")
    t = r.text(".shipPanel")
    r.ok(
        "R2 trang ngưng: ghi Thiếu giờ",
        "Do cảng (Stop 1)\nThiếu giờ" in t and "chưa đọc được bảng này" in t,
        t,
    )
    t = r.text(".rank")
    r.ok(
        "R2 bảng Break Time chưa đọc: cột nhóm ghi Chưa có, tổng 1,0",
        any(
            "Chưa có" in x and "1,0" in x and "0,0" not in x
            for x in pg.locator(".rank tbody tr").all_inner_texts()
        ),
        t,
    )
    r.ok(
        "R2 cẩu thiếu giờ: ghi rõ",
        "Kẹt khóa xoay" in r.text("main")
        and "Thiếu giờ"
        in pg.locator(".stopRow", has_text="Kẹt khóa xoay").inner_text(),
    )
    f = r.file()
    r.ok("R2 tệp: giờ trống có lý do", all(x[9] for x in f[1:] if not x[6]), f)
    r.go(f"open={b['id']}")
    t = r.text(".drawer")
    r.ok(
        "R3 ô cỡ thiếu: ghi Chưa có, không ghi 0",
        "Đảo chuyển\tChưa có\t0\tChưa có" in t and "còn thiếu số" in t,
        t[-260:],
    )
    r.go(f"open={c['id']}")
    t = r.text(".drawer")
    r.ok(
        "R4 thiếu bảng cẩu: không nói cẩu không ngưng",
        "0 lần" not in t.split("Từng cẩu ngưng")[1][:60]
        and "chưa biết cẩu ngưng bao lâu" in t,
        t[-300:],
    )
    r.go("")
    r.ok(
        "R5 một chuyến nhiều ghi chú: đếm một chuyến",
        "cần kiểm tra (1)" in r.text(".need"),
        r.text(".need"),
    )
    r.ok("R5 bảng ghi +2", "+2" in r.text("main tbody"))
    r.click(".need")
    r.ok(
        "R5 danh sách có đủ ba ghi chú",
        all(
            x in r.text(".drawer") for x in ("Ghi chú một", "Ghi chú hai", "Ghi chú ba")
        ),
    )
    s.data = dict(
        keep,
        calls=lab + [dict(keep["calls"][5], id="no", atb=None)],
        held=[],
        lastBatch=None,
    )
    r.go("tab=cranes")
    r.click("[data-lang=en]")
    f = r.file()
    r.ok(
        "R8 tệp QC tải ở EN vẫn tiếng Việt",
        not any("Working hours" in x[14] or "match" in x[14] for x in f)
        and any("Chưa đủ giờ" in x[14] for x in f),
        [x[14] for x in f],
    )
    r.go("todo=1")
    r.ok(
        "R8 màn EN không lẫn chữ Việt của ta",
        "ATB missing" in r.text(".drawer") and "Thiếu ATB" not in r.text(".drawer"),
    )
    pg.evaluate("localStorage.clear()")
    s.data = dict(
        keep,
        lastBatch=dict(
            at=keep["readAt"],
            processed=0,
            skipped=1,
            held=[
                dict(
                    ship="TAU A · 1",
                    file="a.xlsx",
                    reason="Thiếu ATD",
                    next="Điền ATD rồi nhập lại.",
                )
            ],
        ),
    )
    r.go("")
    r.ok(
        "báo cáo vừa nhập bị giữ: nêu tàu, lý do, việc cần làm",
        all(
            k in r.text(".batch")
            for k in ("chưa vào số liệu", "TAU A", "Thiếu ATD", "Điền ATD")
        ),
    )
    return r.end()


def NETok(pg):
    return pg.evaluate("NET.state") == "ok"


# Điện thoại: thanh menu cố định dưới đáy không được che điều khiển đang nhận tiêu điểm khi đi bằng phím Tab
TAB_CAP = 60  # trang nhiều điều khiển nhất (Năng suất QC) có 44 điểm dừng ở 390 px, nên 60 lần đi hết mọi trang; quay lại đầu thì dừng sớm
FOCUSED = """async () => {
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const el = document.activeElement, bar = document.querySelector('nav.bottom');
  if (!el || el === document.body || el === document.documentElement) return null;
  window.__first = window.__first || el;
  const r = el.getBoundingClientRect(), w = document.documentElement.clientWidth, h = document.documentElement.clientHeight, x = Math.min(3, r.width / 4), y = Math.min(3, r.height / 4);
  const points = [[r.left + r.width / 2, r.top + r.height / 2], [r.left + x, r.top + y], [r.right - x, r.top + y], [r.left + x, r.bottom - y], [r.right - x, r.bottom - y]];
  const outside = !r.width || !r.height || r.top < -1 || r.left < -1 || r.bottom > h + 1 || r.right > w + 1;
  const covered = !!bar && !bar.contains(el) && points.some(([px, py]) => bar.contains(document.elementFromPoint(px, py)));
  return { first: el === window.__first, bad: outside || covered, card: el.matches('button.card, button.qcRow'), bar: !!bar && getComputedStyle(bar).position === 'fixed' && bar.getClientRects().length > 0,
    name: el.tagName.toLowerCase() + [...el.classList].map(c => '.' + c).join('') + ' "' + (el.getAttribute('aria-label') || el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 40) + '"' };
}"""


def tab_walk(pg):
    stops = []
    for i in range(TAB_CAP):
        pg.keyboard.press("Tab")
        s = pg.evaluate(FOCUSED)
        if stops and (s is None or s["first"]):
            break
        if s:
            stops.append(dict(s, at=i + 1))
    return stops


def focus(p):
    r = Run(p, "kho")
    r.new(390, 844, is_mobile=True, has_touch=True)
    for name, q in (
        ("tổng quan", ""),
        ("tàu", "tab=vessels"),
        ("năng suất QC", "tab=cranes"),
        ("ngưng làm hàng", "tab=delays"),
        ("thị trường", "tab=market"),
        ("container", "tab=containers"),
        ("kế hoạch cầu bến", "tab=berthplan"),
    ):
        r.go(q)
        s = tab_walk(r.pg)
        bad = [x for x in s if x["bad"]]
        bar = bool(s) and all(x["bar"] for x in s)
        cards = sum(
            x["card"] for x in s
        )  # không thấy thanh dưới hoặc không tới được thẻ nào thì coi là sai, không cho đạt rỗng
        r.ok(
            f"điện thoại Tab {name}: điều khiển đang chọn không bị thanh dưới che",
            bar and cards and not bad,
            f"{len(bad)}/{len(s)} điểm dừng bị che hoặc ra ngoài màn; đầu tiên: Tab thứ {bad[0]['at']}, {bad[0]['name']}"
            if bad
            else f"không kiểm được: thấy thanh dưới {bar}, thẻ danh sách đã tới {cards}/{len(s)} điểm dừng",
        )
    return r.end()


if __name__ == "__main__":
    want = sys.argv[1] if len(sys.argv) > 1 else ""
    jobs = [(f"số {k}", figures(k), "so") for k in ("mau", "lon", "kho")] + [
        ("điều hướng", navigation, "dieuhuong"),
        ("tình trạng", states, "tinhtrang"),
        ("tiêu điểm", focus, "tieudiem"),
    ]

    def one(job):
        with sync_playwright() as p:
            try:
                return job[0], job[1](p)
            except Exception:
                import traceback

                return job[0], [
                    (
                        False,
                        "dừng giữa chừng",
                        (
                            lambda t: [
                                x
                                for x in t.splitlines()
                                if "kiem.py" in x or "locator(" in x
                            ]
                        )(traceback.format_exc())[-3:],
                    )
                ]

    jobs = [j for j in jobs if not want or j[2] == want]
    if not jobs:
        sys.exit(f"Không có nhóm nào tên {want}. Xem README.md.")
    bad = n = 0
    with ThreadPoolExecutor(3) as pool:
        for name, log in pool.map(one, jobs):
            fail = [x for x in log if not x[0]]
            n += len(log)
            bad += len(fail)
            print(f"{name}: {len(log) - len(fail)}/{len(log)} đạt")
            [print("  SAI", x[1], x[2]) for x in fail]
    print("Tổng", n, "sai", bad)
    sys.exit(bool(bad))

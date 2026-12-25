"""Kiểm Hàng hóa, Kế hoạch cầu bến, Hệ thống. Số đúng tính lại ở đây bằng Python, không dùng mã của trang.
python -B kiem_ba_trang.py [hang | dubao | cauben | khac | thieu | giaodien]"""

import collections
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from playwright.sync_api import sync_playwright
from kiem import Run, whole, num, vn

T = datetime.fromisoformat
KS = ("dis", "load", "shift")
BAD = ("NaN", "Infinity", "undefined", "null", "Invalid")


def work(c, k):
    return sum(c["cargo"][k]["full"]) + sum(c["cargo"][k]["empty"])


def fits(c):
    return bool(c["cargo"]) and sum(work(c, k) for k in KS) == c["conts"]


def dated(c):
    return any(f["kind"] == "date" for f in c["flags"])


def near(a, b, e=0.6):
    return abs(a - b) <= e


def copy(x):
    return json.loads(json.dumps(x))


def val(t):
    return num(t.replace("%", "").replace("+", "").split()[0])


def cells(r, sel):
    return r.pg.locator(sel).evaluate_all(
        "e=>e.map(r=>[...r.cells].map(c=>c.innerText.trim()))"
    )


def kpi(r, i):
    return r.pg.locator(".kpis.four .kpi strong").nth(i).inner_text()


def split(calls):
    t = collections.Counter()
    for c in calls:
        if not fits(c):
            t["left"] += 1
            continue
        t["calls"] += 1
        t["conts"] += c["conts"]
        t["teu"] += c["teu"]
        for k in KS:
            for f in ("full", "empty"):
                for z in range(3):
                    v = c["cargo"][k][f][z]
                    t[k] += v
                    t[f] += v
                    t[z] += v
    return t


def cargo(kind, q=""):
    def job(p):
        r = Run(p, kind)
        C = [
            c
            for c in r.s.data["calls"]
            if not q or (c["op"] == "LNB" and c["atb"] >= "2026")
        ]
        t = split(C)
        n = t["conts"]
        r.go("tab=market" + q)
        r.ok(
            "Thị trường: thẻ số",
            num(kpi(r, 0).split()[0]) == n
            and near(val(kpi(r, 1)), t["dis"] / n * 100)
            and near(val(kpi(r, 2)), t["load"] / n * 100)
            and near(val(kpi(r, 3)), t["shift"] / n * 100, 0.06),
            [kpi(r, i) for i in range(4)],
        )
        rows = cells(r, ".plain tbody tr")
        ok = True
        for x in rows:
            o = split([c for c in C if c["op"] == x[0]])
            ok &= [num(x[i]) for i in (1, 2, 4, 5, 7, 8, 9, 10)] == [
                o[k]
                for k in (
                    "calls",
                    "conts",
                    "dis",
                    "load",
                    "shift",
                    "full",
                    "empty",
                    "teu",
                )
            ]
        r.ok(
            "Thị trường: từng hãng và tổng",
            ok and sum(num(x[2]) for x in rows) == n,
            rows[:2],
        )
        r.click(".trend summary")
        s = [x for x in cells(r, ".nums tbody tr") if len(x) == 7]
        r.ok(
            "Thị trường: bảng số của biểu đồ = tổng trừ chuyến sai ngày",
            sum(num(x[5]) for x in s)
            == sum(c["conts"] for c in C if fits(c) and not dated(c))
            and all(num(x[2]) + num(x[3]) + num(x[4]) == num(x[5]) for x in s),
            len(s),
        )
        r.ok(
            "Thị trường: nói ra chuyến chưa đủ chi tiết",
            (f"{t['left']} chuyến chưa đủ chi tiết hàng" in r.text("main"))
            == (t["left"] > 0),
        )
        r.ok(
            "Thị trường: nói ra khi có thể tính hai lần",
            ("đang tính hai lần" in r.text("main"))
            == any(f["kind"] == "revision" for c in C for f in c["flags"]),
        )
        if t["left"]:
            r.click("[data-see=left] summary")
            r.ok(
                "danh sách chuyến bị loại có lý do",
                r.pg.locator("[data-see=left] button").count() == t["left"]
                and all(
                    len(x.split("\n")) == 2
                    for x in r.pg.locator("[data-see=left] button").all_inner_texts()
                ),
            )
        f = r.file()
        h, f = f[0], f[1:]
        r.ok(
            "tệp hàng hóa: đủ chuyến, cột cộng đúng, chuyến bị loại có lý do",
            len(f) == len(C)
            and len(h) == 26
            and sum(int(x[23]) for x in f if "chưa tính" not in x[25]) == n
            and all(
                sum(map(int, x[5:23])) == int(x[23])
                for x in f
                if "chưa tính" not in x[25]
            )
            and sum("chưa tính" in x[25] for x in f) == t["left"]
            and all(x[24] or "Thiếu TEU" in x[25] for x in f),
            len(f),
        )
        r.go("tab=containers" + q)
        r.ok(
            "Container: thẻ số",
            all(
                near(val(kpi(r, i)), v / n * 100)
                for i, v in enumerate((t["full"], t["empty"], t[0], t[1] + t[2]))
            ),
            [kpi(r, i) for i in range(4)],
        )
        ok = True
        for x in cells(r, ".plain tbody tr"):
            o = split([c for c in C if c["op"] == x[0]])
            ok &= [num(x[i]) for i in (1, 2, 3, 4, 6, 7, 8, 9)] == [
                o[k] for k in ("calls", "conts", "full", "empty", 0, 1, 2, "teu")
            ]
        r.ok("Container: từng hãng", ok)
        return r.end()

    return job


def months(C, key=lambda d: (d.year, d.month)):
    m = {}
    for c in sorted((c for c in C if fits(c) and not dated(c)), key=lambda c: c["atb"]):
        x = m.setdefault(key(T(c["atb"])), [0, 0, 0])
        x[0] += 1
        x[1] += work(c, "dis")
        x[2] += work(c, "load")
    return m


def forecast(p):
    r = Run(p, "lon")
    keep = r.s.data
    C = keep["calls"]
    m = months(C)
    ks = list(m)
    full = ks[:-1]

    def tot(k):
        return m[k][1] + m[k][2]

    def box():
        return r.text(".guessBox")

    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "tệp đúng từng tháng",
        [list(map(int, x[1:4])) for x in f] == [m[k] for k in reversed(ks)],
        f[:2],
    )
    est = [round(sum(m[k][i] for k in full[-3:]) / 3 + 1e-9) for i in (1, 2)]
    r.ok(
        "ước tính = trung bình 3 tháng liền trước, bỏ tháng đang chạy",
        num(kpi(r, 3).split()[0]) == sum(est) and "07/2026" in box(),
        (box(), est),
    )
    r.ok(
        "tháng đang chạy: có ghi chú, không so phần trăm",
        f[0][7] == "Chưa hết tháng" and f[0][5] == "" and not f[1][7],
        f[0],
    )
    r.ok(
        "so với tháng trước",
        near(float(f[1][5]), (tot(full[-1]) / tot(full[-2]) - 1) * 100, 1e-6),
    )
    ts = full[3:][-12:]
    off = (
        sum(
            abs(
                round(sum(tot(k) for k in full[full.index(x) - 3 : full.index(x)]) / 3)
                - tot(x)
            )
            for x in ts
        )
        / sum(tot(x) for x in ts)
        * 100
    )
    r.ok(
        "mức lệch khi thử lại, chỉ dùng tháng trước đó",
        f"{len(ts)} tháng đã qua" in r.text(".qcFoot")
        and f"lệch bình quân {vn(off)}%" in r.text(".qcFoot"),
        (off, r.text(".qcFoot")),
    )
    for per, key, cnt in (
        ("quarter", lambda d: (d.year, (d.month - 1) // 3), 7),
        ("year", lambda d: d.year, 2),
    ):
        r.go(f"tab=forecast&per={per}")
        f = r.file()[1:]
        g = months(C, key)
        r.ok(
            f"gộp theo {per}",
            [int(x[4]) for x in f] == [v[1] + v[2] for v in reversed(g.values())]
            and len(f) == cnt
            and bool(f[0][7])
            and not f[1][7],
            f[:2],
        )
    r.go("tab=forecast&from=2026-05-15")
    f = r.file()[1:]
    r.ok(
        "lọc cắt giữa tháng 05: tháng 05 chưa đủ, không ước tính",
        f[-1][0] == "Tháng 05/2026"
        and "bộ lọc" in f[-1][7]
        and "Chưa đủ dữ liệu" in box()
        and "04/2026, 05/2026" in box(),
        (f[-1], box()),
    )
    r.go("tab=forecast&to=2026-03-31")
    r.ok(
        "lọc đến hết tháng 03: ước tính tháng 04 từ 01, 02, 03",
        "04/2026" in box()
        and num(kpi(r, 3).split()[0])
        == sum(
            round(sum(m[(2026, k)][i] for k in (1, 2, 3)) / 3 + 1e-9) for i in (1, 2)
        ),
        box(),
    )
    # nguồn dừng sớm: hôm nay là tháng 9, báo cáo chỉ đến 21/07
    r.s.data = dict(keep, readAt="2026-09-10T08:00:00")
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "nguồn dừng 21/07: tháng 08 không thành 0, tháng 07 không tính là đủ",
        f[0][0] == "Tháng 07/2026"
        and "21/07/2026" in f[0][7]
        and "các tháng sau chưa có báo cáo" in r.text(".qcFoot"),
        (f[:2], r.text(".qcFoot")),
    )
    r.ok(
        "nguồn dừng sớm: không ước tính, nêu tháng thiếu",
        "Chưa đủ dữ liệu" in box() and "07/2026, 08/2026" in box(),
        box(),
    )
    # mất cả tháng 05 trong nguồn
    r.s.data = dict(keep, calls=[c for c in C if c["atb"][:7] != "2026-05"])
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "thiếu cả tháng 05: để trống, có lý do, không so tháng sau với 0",
        f[2][0] == "Tháng 05/2026"
        and f[2][4] == ""
        and bool(f[2][7])
        and f[1][5] == ""
        and "Thiếu 05/2026" in box(),
        (f[1:3], box()),
    )
    # một hãng thật sự không có tàu tháng 05, nguồn chung vẫn đủ
    r.s.data = dict(
        keep,
        calls=[c for c in C if not (c["atb"][:7] == "2026-05" and c["op"] == "LND")],
    )
    r.go("tab=forecast&op=LND")
    f = r.file()[1:]
    r.ok(
        "hãng không có tàu trong tháng đủ nguồn: là 0 thật, vẫn ước tính",
        f[2][:5] == ["Tháng 05/2026", "0", "0", "0", "0"]
        and not f[2][7]
        and "Chưa đủ" not in box(),
        (f[2], box()),
    )
    x = copy(C[-30])
    x.update(id="lech", conts=x["conts"] + 1)
    r.s.data = dict(keep, calls=[c for c in C if c["id"] != C[-30]["id"]] + [x])
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "tháng có chuyến bị loại: ghi thiếu 1 chuyến",
        sum("Thiếu 1 chuyến" in y[7] for y in f) == 1,
        [y[7] for y in f][:4],
    )
    r.s.data = dict(keep, calls=[c for c in C if c["atb"] >= "2025-01-20"])
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "tháng đầu nguồn bắt đầu giữa tháng: chưa đủ",
        f[-1][0] == "Tháng 01/2025" and bool(f[-1][7]) and f[-2][5] == "",
        f[-2:],
    )
    return r.end()


def berth(p):
    r = Run(p, "lon")
    C = r.s.data["calls"]
    pg = r.pg
    day = collections.defaultdict(list)
    came = collections.defaultdict(list)
    for c in C:
        d = T(c["atb"]).replace(hour=0, minute=0, second=0)
        came[d].append(c)
        while d < T(c["atd"]):
            day[d].append(c)
            d += timedelta(1)
    r.go("tab=berthplan")
    f = r.file()[1:]
    want = [
        [
            d.strftime("%d/%m/%Y"),
            str(len(v)),
            str(sum(c["craneCount"] for c in v))
            if all(c["craneCount"] for c in v)
            else "",
            str(len(came[d])),
            str(sum(c["conts"] for c in came[d])),
            str(sum(c["teu"] for c in came[d])),
        ]
        for d, v in sorted(day.items(), reverse=True)
    ]
    r.ok(
        "từng ngày đúng, thiếu cẩu để trống có lý do, cont không lặp",
        [[x[0], x[1], x[3], x[4], x[5], x[6]] for x in f] == want
        and all(x[3] or "thiếu số liệu cẩu" in x[8] for x in f)
        and sum(int(x[5]) for x in f) == sum(c["conts"] for c in C),
        (f[3], want[3]),
    )
    r.ok(
        "thẻ số",
        num(kpi(r, 0)) == len(C)
        and num(kpi(r, 1).split()[0]) == len(day)
        and val(kpi(r, 2)) == max(map(len, day.values()))
        and near(val(kpi(r, 3)), sum(map(len, day.values())) / len(day), 0.06),
        [kpi(r, i) for i in range(4)],
    )
    wk = [0] * 7
    for d, v in day.items():
        wk[d.weekday()] += len(v)
    r.ok(
        "theo thứ", [num(x) for x in pg.locator(".week b").all_inner_texts()] == wk, wk
    )
    r.ok(
        "23:00–01:00 hai ngày, rời 00:00 không thêm, trong ngày một",
        pg.evaluate(
            "()=>[[23,25],[8,24],[8,9]].map(([a,b])=>daysOf({atb:new Date(2026,4,3,a),atd:new Date(2026,4,3,b)}).length)"
        )
        == [2, 1, 1],
    )
    for k in sorted({c["berth"] for c in C}):
        mine = [c for c in C if c["berth"] == k]
        last = max(mine, key=lambda c: c["atb"])
        box = next(
            x for x in pg.locator(".kpi.berth").all_inner_texts() if x.split()[0] == k
        )
        n = sum(any(c["berth"] == k for c in v) for v in day.values())
        r.ok(
            f"{k}: chuyến gần nhất, số chuyến, ngày có tàu",
            last["name"] in box and f"{len(mine)} chuyến · {n} ngày" in box,
            box,
        )
    n = sum(
        T(c["atb"]) < datetime(2026, 8, 1) and T(c["atd"]) > datetime(2026, 7, 1)
        for c in C
    )
    r.ok("bảng tháng 07 đủ thanh", pg.locator(".stayBar").count() == n, n)
    r.click("[data-mon='2026-06']")
    r.ok(
        "lùi một tháng, giữ tiêu điểm",
        "06/2026" in r.text(".boardPanel h2")
        and "mon=2026-06" in pg.url
        and pg.evaluate("document.activeElement.tagName") == "BUTTON",
    )
    y = pg.evaluate("scrollY")
    r.click(".stayBar")
    r.ok("bấm thanh mở chuyến", "open=" in pg.url)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(120)
    r.ok(
        "đóng: vẫn tháng 06, giữ chỗ cuộn",
        "mon=2026-06" in pg.url and pg.evaluate("scrollY") == y,
    )
    r.click("[data-per=month]")
    f = r.file()[1:]
    r.ok(
        "theo tháng",
        len(f) == 19
        and sum(int(x[1]) for x in f) == len(C)
        and sum(int(x[2]) for x in f) == len(day)
        and "19 tháng" in r.text("[data-act=export]"),
        len(f),
    )
    r.go("tab=berthplan&rank=busy")
    f = r.file()[1:]
    r.ok(
        "đông tàu trước",
        [int(x[1]) for x in f] == sorted((int(x[1]) for x in f), reverse=True),
    )
    r.go("tab=berthplan&from=2026-07-01&to=2026-07-10&berth=B-04")
    r.ok(
        "lọc một cầu, mười ngày",
        pg.locator(".kpi.berth").count() == 1
        and pg.locator(".board>b").count() == 2
        and "trên 10 ngày" in kpi(r, 1)
        and "Tàu cập trước ngày bắt đầu lọc" in r.text("main"),
        kpi(r, 1),
    )
    pg.set_viewport_size({"width": 1366, "height": 768})
    r.go("tab=berthplan")
    pg.set_viewport_size({"width": 1120, "height": 768})
    pg.wait_for_timeout(300)
    r.ok(
        "kéo hẹp cửa sổ: tên trên bảng tính lại",
        pg.evaluate(
            "(()=>{const a=document.querySelector('.board').outerHTML;render();return a===document.querySelector('.board').outerHTML})()"
        ),
    )
    x = copy(C[3])
    x.update(id="kc", berth="", op="", craneCount=None, teu=None)
    z = copy(C[4])
    z.update(
        id="sai",
        atd="2027-09-01T00:00:00",
        flags=[dict(kind="date", text="Kiểm tra ngày giờ", detail="ATD lệch")],
    )
    r.s.data = dict(r.s.data, calls=C + [x, z])
    r.go("tab=berthplan")
    t = r.text("main")
    r.ok(
        "thiếu tên cầu vẫn hiện, sai ngày thì loại và nêu tên",
        "Chưa ghi cầu" in t
        and "Chưa tính 1 chuyến cần kiểm tra ATB, ATD" in t
        and val(kpi(r, 2)) <= 4,
        kpi(r, 2),
    )
    r.go("tab=market")
    r.ok(
        "thiếu tên hãng: có dòng riêng, không bấm được, báo thiếu TEU",
        "Chưa ghi hãng" in r.text(".plain")
        and pg.locator(".plain tr.still").count() == 1
        and "1 chuyến thiếu TEU" in r.text(".kpis"),
    )
    return r.end()


def other(p):
    r = Run(p, "lon")
    pg = r.pg
    C = r.s.data["calls"]
    keep = r.s.data
    r.go("tab=market")
    pg.locator(".plain tbody tr").nth(1).click()
    pg.wait_for_timeout(60)
    r.ok(
        "bấm một hãng: chỉ còn hãng đó, giữ tiêu điểm",
        "op=LNB" in pg.url
        and pg.locator(".plain tbody tr").count() == 1
        and pg.evaluate("document.activeElement.dataset.line") == "LNB",
    )
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(60)
    r.ok(
        "bấm lại: mọi hãng",
        "op=" not in pg.url and pg.locator(".plain tbody tr").count() == 4,
    )
    pg.go_back()
    pg.wait_for_timeout(80)
    r.ok("Back: lại chỉ một hãng", "op=LNB" in pg.url)
    r.go("tab=market")
    r.click("[data-per=quarter]")
    r.ok(
        "gộp theo quý, giữ tiêu điểm",
        "theo quý" in r.text("main")
        and pg.evaluate("document.activeElement.dataset.per") == "quarter",
    )
    pg.locator(".bars").focus()
    pg.keyboard.press("ArrowLeft")
    pg.keyboard.press("ArrowLeft")
    r.ok(
        "đọc cột bằng phím", "Quý 2/2026" in r.text(".bars .tip"), r.text(".bars .tip")
    )
    r.click("nav.side [data-go=berthplan]")
    r.ok(
        "sang trang khác không kéo theo cách gộp",
        "per=" not in pg.url and "Từng ngày có tàu" in r.text("main"),
    )
    for old, title in (
        ("market", "Hàng hóa · Thị trường"),
        ("containers", "Hàng hóa · Container"),
        ("forecast", "Hàng hóa · Dự báo"),
        ("berthplan", "Kế hoạch cầu bến"),
        ("config", "Hệ thống"),
    ):
        r.go(f"tab={old}&from=2026-06-01&op=LNB")
        r.ok(
            f"liên kết cũ {old} mở ở trang mới, giữ bộ lọc",
            "/moi/" in pg.url
            and r.text("h1") == title
            and (
                old == "config"
                or pg.locator("[data-f=from]").input_value() == "2026-06-01"
            ),
        )
    for page in ("market", "containers", "forecast", "berthplan"):
        r.go(f"tab={page}&from=2030-01-01")
        t = r.text("main")
        r.ok(
            f"{page} không có chuyến: khóa Tải về, có Xóa lọc",
            pg.locator("[data-act=export]").is_disabled()
            and not any(w in t for w in BAD)
            and pg.locator(".halt [data-act=clear]").count() == 1,
            t[-200:],
        )
        r.go(f"tab={page}&vessel=DEMO%20JADE&from=2026-07-17&to=2026-07-17")
        t = r.text("main")
        r.ok(f"{page} chỉ một chuyến", not any(w in t for w in BAD) and "1 chuyến" in t)
    # Hệ thống
    r.go("tab=config")
    low = sum(c["nmph"] < 50 for c in C)
    pg.locator("#kpiBox").fill("50")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(60)
    r.ok(
        "đổi KPI ở Hệ thống: ở lại trang, ghi mức mới",
        r.text("h1") == "Hệ thống" and "Đang dùng 50" in r.text(".kpiSet"),
    )
    r.click("nav.side [data-go=overview]")
    r.ok("Tổng quan đếm lại theo 50", f"{low} chuyến dưới KPI 50" in r.text(".kpis"))
    r.click("nav.side [data-go=config]")
    pg.locator("#kpiBox").fill("999")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(60)
    r.ok(
        "KPI 999 không nhận",
        "Nhập số từ" in r.text(".kpiSet") and pg.evaluate("kpi()") == 50,
    )
    r.click("nav.side [data-go=vessels]")
    r.click("nav.side [data-go=config]")
    r.ok(
        "sang trang khác rồi về: hết báo lỗi, ghi mức đang dùng",
        pg.locator("#kpiBox").input_value() == "50"
        and "Nhập số từ" not in r.text(".kpiSet"),
    )
    r.click("[data-act=kpibase]")
    r.ok(
        "về mức chung",
        pg.locator("#kpiBox").input_value() == "45" and r.text("h1") == "Hệ thống",
    )
    r.ok(
        "Hệ thống: số chuyến, số dòng QC, số cần kiểm tra",
        all(
            x in r.text(".facts")
            for x in (
                whole(len(C)),
                whole(sum(len(c["qc"]) for c in C)) + " dòng",
                "7 chuyến",
            )
        ),
        r.text(".facts"),
    )
    r.ok("lối sang Dashboard cũ còn", pg.locator(".facts a[href='/cu']").count() == 1)
    r.click(".facts [data-act=todo]")
    r.ok("Hệ thống mở danh sách cần kiểm tra", pg.locator(".drawer .item").count() == 7)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(100)
    r.s.state = "503"
    pg.evaluate("load()")
    pg.wait_for_function("NET.state=='busy'")
    pg.wait_for_timeout(60)
    r.ok(
        "Hệ thống khi đang ghi",
        "đang ghi số liệu" in r.text(".state")
        and pg.locator("[data-act=retry]").count() == 1,
    )
    r.s.state = "500"
    pg.evaluate("load()")
    pg.wait_for_function("NET.state=='down'")
    pg.wait_for_timeout(60)
    r.ok("Hệ thống khi mất kết nối", "Chưa đọc được số liệu mới" in r.text(".state"))
    r.s.state = "401"
    r.go("tab=config")
    r.ok("mất quyền: không lộ số", pg.locator(".facts").count() == 0)
    r.s.state = "trong"
    r.go("tab=config")
    r.ok(
        "chưa có báo cáo",
        "Chưa có báo cáo tàu nào" in r.text(".state")
        and not any(w in r.text("main") for w in BAD),
    )
    r.s.state = "ok"
    # Tổng tạm tính theo cờ của máy chủ
    r.go("tab=market")
    r.ok("không có cờ: không ghi Tổng tạm tính", pg.locator(".prov").count() == 0)
    r.s.data = dict(
        keep, meta=dict(kpiTarget=45, totalsProvisional=True, dbStatus="healthy")
    )
    r.go("tab=market&from=2026-07-20")
    r.ok(
        "có cờ: ghi Tổng tạm tính cả khi bộ lọc ẩn chuyến có cảnh báo",
        "Tổng tạm tính" in r.text("header.top"),
    )
    r.click(".prov")
    r.ok("bấm nhãn mở danh sách", pg.locator(".drawer").count() == 1)
    r.s.data = dict(keep, meta=dict(dbStatus="csv_fallback"))
    r.go("tab=config")
    r.ok("đọc từ CSV: nói rõ", "Đang đọc từ tệp CSV" in r.text(".state"))
    r.s.data = keep
    r.go("tab=forecast")
    r.click("[data-lang=en]")
    r.ok(
        "EN: tiêu đề và ghi chú đổi, tệp vẫn tiếng Việt",
        r.text("h1") == "Cargo · Forecast"
        and "still running" in r.text(".plain")
        and r.file()[1][0].startswith("Tháng"),
    )
    vi = "ạảãàáâậầấẩẫăắằặẳẵóòọõỏôộổỗồốơờớợởỡéèẻẹẽêếềệểễúùụủũưựữửừứíìịỉĩýỳỷỵỹđ"
    for page in ("market", "containers", "forecast", "berthplan", "config"):
        r.go(f"tab={page}")
        bad = [
            line
            for line in r.text("main").split("\n")
            if any(ch in line.lower() for ch in vi)
        ]
        r.ok(f"EN {page} không lẫn chữ Việt", not bad, bad[:4])
    errs, away = r.errs, r.away
    r.new(390, 844, is_mobile=True, has_touch=True)
    pg = r.pg
    r.go("tab=more")
    r.ok("điện thoại: Thêm có đủ năm mục", pg.locator(".todo a").count() == 5)
    r.click(".todo [data-go=market]")
    r.click(".cards .card")
    r.ok(
        "điện thoại: chạm một hãng để lọc",
        "op=" in pg.url
        and pg.locator(".bottom [aria-current]").inner_text().strip() == "Thêm",
        pg.url,
    )
    r.errs += errs
    r.away += away
    return r.end()


def gaps(p):
    """Mười tám lỗi người rà độc lập tìm ra: thiếu dữ liệu, lọc ngày, qua ngày mới, màn hình nhỏ."""
    r = Run(p, "lon")
    pg = r.pg
    keep = r.s.data
    C = keep["calls"]

    def box():
        return r.text(".guessBox")

    def main():
        return r.text("main")

    def data(pick, change, **more):
        out = [copy(c) for c in C]
        for c in out:
            if pick(c):
                change(c)
        r.s.data = dict(keep, calls=out, **more)

    def broken(c):
        return c.update(conts=c["conts"] + 1)

    def wrong(c):
        return c["flags"].append(
            dict(kind="date", text="Kiểm tra ngày giờ", detail="ATD lệch")
        )

    june = [c for c in C if c["atb"][:7] == "2026-06"]
    one = june[len(june) // 2]["id"]
    data(lambda c: c["id"] == one, broken)
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "1 một chuyến bị loại: tháng đó chưa đủ, không so, không ước tính",
        f[1][0] == "Tháng 06/2026"
        and f[1][5] == ""
        and "Thiếu 1 chuyến" in f[1][7]
        and "Chưa đủ dữ liệu" in box()
        and "06/2026" in box(),
        (f[1], box()),
    )
    data(lambda c: c["atb"][:7] == "2026-06", broken)
    r.go("tab=forecast")
    f = r.file()[1:]
    r.ok(
        "1 mọi chuyến trong tháng bị loại: để trống, không phải 0",
        f[1][4] == "" and f"Thiếu {len(june)} chuyến" in f[1][7],
        f[1],
    )
    data(lambda c: c["id"] == one, wrong)
    r.go("tab=forecast")
    r.ok(
        "2 chuyến sai ngày: nêu ra, không ước tính",
        "1 chuyến cần kiểm tra ngày giờ, chưa tính" in main()
        and "Chưa đủ dữ liệu" in box(),
        box(),
    )
    r.s.data = keep
    r.go("tab=forecast")
    last = max(T(c["atb"]) for c in C if c["atb"][:7] == "2026-07")
    r.ok("3 đã có … ATB đến đúng ngày", f"ATB đến {last:%d/%m}" in box(), box())
    free = box()
    r.go(f"tab=forecast&to={keep['readAt'][:10]}")
    r.ok("10 đến ngày = hôm nay: ước tính y nguyên", box() == free, box())
    r.go("tab=forecast&from=2026-05-15")
    r.ok(
        "8 bộ lọc ngày cắt mất tháng: nói do bộ lọc",
        "Bộ lọc ngày chưa gồm đủ 04/2026, 05/2026" in box(),
        box(),
    )
    data(lambda c: c["op"] == "LNB", lambda c: c.update(teu=None))
    r.go("tab=market")
    x = next(x for x in cells(r, ".plain tbody tr") if x[0] == "LNB")
    r.ok(
        "4 hãng thiếu hết TEU: không ghi 0",
        x[-1] not in ("0", "") and not x[-1][0].isdigit(),
        x,
    )
    r.go("tab=market&op=LNB")
    r.ok(
        "4 thẻ không ghi 0 TEU",
        "0 TEU" not in main().split("\n") and "chuyến thiếu TEU" in r.text(".kpis"),
        r.text(".kpis"),
    )
    data(
        lambda c: c["id"] == one,
        lambda c: c["flags"].append(
            dict(
                kind="revision",
                text="Đối chiếu",
                detail="Hai báo cáo cùng số chuyến",
                group="g",
            )
        ),
    )
    r.go("tab=berthplan")
    r.ok(
        "5 cầu bến nói ra khi một tàu có thể tính hai lần",
        "đang tính hai lần" in main(),
    )
    data(
        lambda c: c["id"] == june[-1]["id"],
        lambda c: c.update(atb="2026-06-30T10:00:00", atd="2026-07-02T10:00:00"),
    )
    r.go("tab=berthplan&to=2026-06-30")
    r.ok(
        "6 lọc đến 30/06: bảng mở ở tháng 06",
        "06/2026" in r.text(".boardPanel h2")
        and pg.locator(".boardPanel .btn").nth(1).is_disabled(),
        r.text(".boardPanel h2"),
    )
    data(lambda c: "2026-06-08" <= c["atb"][:10] <= "2026-06-14", broken)
    n = sum("2026-06-08" <= c["atb"][:10] <= "2026-06-14" for c in C)
    r.go("tab=market&per=week")
    r.click(".trend summary")
    t = r.text(".nums")
    r.ok(
        "7 tuần chỉ có chuyến bị loại: không nói Không có chuyến",
        f"{n} chuyến chưa đủ chi tiết" in t,
        (n, t[:200]),
    )
    r.s.data = keep
    r.go("tab=forecast")
    r.s.data = dict(keep, readAt="2026-08-01T07:00:00")
    pg.evaluate("load()")
    pg.wait_for_timeout(500)
    r.ok(
        "9 qua tháng mới: trang vẽ lại, tháng cần ước tính là 08",
        "08/2026" in box(),
        box(),
    )
    data(lambda c: True, wrong)
    errs = len(r.errs)
    r.go("tab=market")
    r.go("tab=market&per=month")
    r.go("tab=berthplan")
    r.go("tab=forecast")
    r.ok(
        "11 mọi chuyến sai ngày: không lỗi",
        len(r.errs) == errs and not any(w in main() for w in BAD),
        r.errs,
    )
    data(lambda c: True, lambda c: c.update(cargo=None))
    for page in ("market", "containers", "forecast"):
        r.go(f"tab={page}")
        r.ok(
            f"18 {page} chưa lọc gì: không đổ cho bộ lọc",
            "khớp. Chọn lại" not in main()
            and pg.locator(".halt [data-act=todo]").count() == 1
            and pg.locator(".halt [data-act=clear]").count() == 0,
            r.text(".halt"),
        )
    data(lambda c: c["id"] == one, lambda c: c.update(berth=""))
    r.go("tab=berthplan")
    f = r.file()[1:]
    bad = [x for x in f if "chưa ghi cầu bến" in x[8]]
    r.ok(
        "16 tệp cầu bến nêu tàu chưa ghi cầu",
        bool(bad)
        and all(x[2] == ", ".join(y for y in x[2].split(", ") if y) for x in bad),
        bad[:1],
    )
    last = copy(keep["lastBatch"])
    last["held"] = keep["held"][:2] or [1, 2]
    last["processed"] = 1
    r.s.data = dict(keep, lastBatch=last)
    r.go("tab=config")
    r.ok(
        "17 lần nhập gần nhất còn báo cáo chưa vào: nói ra",
        "1 chuyến đã vào số liệu" in r.text(".facts")
        and f"Kiểm tra {len(last['held'])} báo cáo lần này" in r.text(".facts"),
        r.text(".facts"),
    )
    data(lambda c: c["id"] == one, broken)
    errs, away = r.errs, r.away
    r.new(390, 844, is_mobile=True, has_touch=True)
    pg = r.pg
    r.go("tab=forecast")
    r.ok(
        "15 điện thoại: thẻ tháng ghi Thiếu 1 chuyến",
        "Thiếu 1 chuyến" in " ".join(pg.locator(".cards .card").all_inner_texts()),
    )
    r.s.data = keep
    r.go("tab=berthplan")
    top = "document.querySelector('.boardPanel .cards').scrollTop"
    pg.evaluate(top + "=240")
    a = pg.evaluate(top)
    pg.evaluate("load()")
    pg.wait_for_timeout(400)
    pg.evaluate("render()")
    r.ok(
        "14 điện thoại: đọc lại số liệu không kéo danh sách về đầu",
        a > 100 and pg.evaluate(top) == a,
        (a, pg.evaluate(top)),
    )
    r.click("[data-mon]:not([disabled])")
    r.ok("14 đổi tháng thì về đầu", pg.evaluate(top) == 0)
    r.errs += errs
    r.away += away
    return r.end()


def look(p):
    """Bốn lỗi giao diện tìm ra ở một lượt rà độc lập: mục dưới chân được tô, nút tải, quay lại, logo trên điện thoại."""
    r = Run(p, "lo")
    pg = r.pg
    keep = r.s.data

    def names():
        return pg.locator(".drawer .item > b").all_inner_texts()

    def label():
        return pg.locator(".drawer").get_attribute("aria-label")

    alln = 2 + len({c["id"] for c in keep["calls"] if c["flags"]})
    r.go()
    t = r.text(".batch")
    r.ok(
        "P1 hai phạm vi ghi khác nhau",
        "Kiểm tra 3 báo cáo lần này" in t
        and f"Tất cả cần kiểm tra ({alln})" in t
        and "2 báo cáo chưa vào" in t
        and "3 chuyến đã vào số liệu" in t,
        t,
    )
    r.click(".need")
    x = names()
    r.ok(
        "P1 một lần bấm: đúng hai báo cáo chưa vào và một chuyến có ghi chú",
        len(x) == 3 and sum("DEMO THU" in y for y in x) == 2 and "todo=new" in pg.url,
        x,
    )
    r.ok(
        "P1 báo cáo chưa vào: có lý do, tên tệp, bước sửa, không bấm được",
        all(
            w in r.text(".drawer")
            for w in ("Thiếu ATD", "TDR_DEMO_THU_1.xlsx", "ứng dụng TDR")
        )
        and pg.locator(".drawer div.item").count() == 3
        and pg.locator(".drawer button.item").count() == 1,
    )
    pg.reload()
    pg.wait_for_function("NET.state=='ok'")
    r.ok("P1 F5 vẫn đúng danh sách lần này", len(names()) == 3)
    r.click(".drawer .item [data-act=todo]")
    r.ok(
        "P1 từ đó sang tất cả",
        len(names()) == alln and label() == "Tất cả cần kiểm tra",
        names(),
    )
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(120)
    r.ok("P1 đóng thì về danh sách lần này", len(names()) == 3)
    r.go()
    r.click(".batch [data-act=todo]")
    r.ok("P1 liên kết phụ mở tất cả", len(names()) == alln)

    def css(sel):
        return pg.evaluate(
            "s=>getComputedStyle(document.querySelector(s)).boxShadow", sel
        )

    r.go()
    r.ok(
        "P1 Tổng quan: Tải về chỉ có viền, nút kiểm tra nổi",
        css("[data-act=export]") == "none" and css(".need") != "none",
    )
    r.go("tab=vessels")
    r.ok("trang phân tích: Tải về nổi", css("[data-act=export]") != "none")
    one = max(keep["calls"], key=lambda c: c["atb"])

    def last(**k):
        return dict(
            dict(
                at=keep["readAt"],
                processed=1,
                skipped=0,
                held=[],
                reports=[one["reportId"]],
            ),
            **k,
        )

    old = [c for c in keep["calls"] if c["flags"]][0]
    r.s.data = dict(keep, held=[], lastBatch=last())
    r.go()
    t = r.text(".batch")
    r.ok(
        "một báo cáo tốt: tên tàu bấm được, việc cũ ghi Tất cả",
        one["name"] in t
        and "lần này" not in t
        and f"Tất cả cần kiểm tra ({alln - 2})" in t
        and pg.locator(".need.now").count() == 0,
        t,
    )
    r.s.data = dict(keep, held=[], lastBatch=last(reports=[old["reportId"]]))
    r.go()
    r.ok(
        "một báo cáo có ghi chú: nói lý do",
        old["flags"][0]["text"] in r.text(".batch")
        and "Kiểm tra báo cáo này" in r.text(".need"),
    )
    r.click(".need")
    r.ok(
        "bấm một lần là vào chuyến đó",
        label() == "Chi tiết chuyến" and old["name"] in r.text(".drawer"),
    )
    r.s.data = dict(
        keep, lastBatch=last(processed=0, held=keep["held"][:1], reports=[])
    )
    r.go()
    r.click(".need")
    r.ok(
        "một báo cáo chưa vào: mở đúng báo cáo đó",
        names() == [keep["held"][0]["ship"]],
        names(),
    )
    lost = copy(keep["calls"][5])
    lost.update(id="no", reportId="no", atb=None, flags=[])
    r.s.data = dict(
        keep,
        held=[],
        calls=keep["calls"] + [lost],
        lastBatch=last(processed=2, reports=["no", one["reportId"]]),
    )
    r.go()
    r.click(".need")
    r.ok(
        "chuyến lần này thiếu ATB cũng được đếm",
        len(names()) == 1 and "Thiếu ATB" in r.text(".drawer"),
        names(),
    )
    r.s.data = keep
    r.go("tab=config")
    r.click(".facts [data-act=recent]")
    r.ok("Hệ thống mở đúng lần nhập", len(names()) == 3)
    line = "s=>getComputedStyle(document.querySelector(s)).textDecorationLine"
    r.go()
    r.ok(
        "P3 tên tàu gạch chân, thẻ mở trang có dấu, thẻ chỉ đọc thì không",
        pg.evaluate(line, "tbody td.nm") == "underline"
        and pg.evaluate(
            "[...document.querySelectorAll('.kpi')].every(e=>(getComputedStyle(e,'::after').content!=='none')===!!e.dataset.go)"
        ),
    )
    r.go("todo=1")
    r.ok(
        "P3 trong danh sách: chuyến mở được gạch chân, báo cáo chưa vào thì không",
        pg.evaluate(line, "button.item>b") == "underline"
        and pg.evaluate(line, "div.item>b") == "none",
    )
    errs, away = r.errs, r.away
    r.new(390, 844, is_mobile=True, has_touch=True)
    pg = r.pg

    def lit():
        return pg.evaluate(
            "[...document.querySelectorAll('.bottom a')].filter(a=>getComputedStyle(a).boxShadow!=='none').map(a=>a.innerText.trim())"
        )

    for page, want in (
        ("overview", "Tổng quan"),
        ("vessels", "Tàu"),
        ("cranes", "QC"),
        ("delays", "Ngưng làm hàng"),
        ("market", "Thêm"),
        ("containers", "Thêm"),
        ("forecast", "Thêm"),
        ("berthplan", "Thêm"),
        ("config", "Thêm"),
        ("more", "Thêm"),
    ):
        r.go(f"tab={page}")
        r.ok(f"P2 {page}: đúng một mục dưới chân được tô", lit() == [want], lit())
        if page not in ("config", "more"):
            r.ok(
                f"P4 {page}: nút tải không có số trần",
                r.text("[data-act=export]").strip() == "Tải về"
                and len(
                    pg.locator("[data-act=export]").get_attribute("aria-label").split()
                )
                >= 4,
                r.text("[data-act=export]"),
            )
    r.go("tab=more")
    r.click(".todo [data-go=berthplan]")
    a = lit()
    pg.go_back()
    pg.wait_for_timeout(100)
    pg.go_back() if "more" not in pg.url else None
    r.ok("P2 vào rồi quay lại", a == ["Thêm"] and lit() == ["Thêm"], (a, lit()))
    r.go()
    r.ok(
        "điện thoại có logo và tên cảng",
        pg.locator(".org").is_visible() and "TÂN THUẬN" in r.text(".org"),
    )
    r.errs += errs
    r.away += away
    return r.end()


if __name__ == "__main__":
    want = sys.argv[1] if len(sys.argv) > 1 else ""
    jobs = [
        (f"hàng hóa {k}{q}", cargo(k, q), "hang")
        for k, q in (
            ("mau", ""),
            ("lon", ""),
            ("kho", ""),
            ("lon", "&op=LNB&from=2026-01-01"),
        )
    ] + [
        ("dự báo", forecast, "dubao"),
        ("cầu bến", berth, "cauben"),
        ("thao tác, Hệ thống", other, "khac"),
        ("thiếu dữ liệu", gaps, "thieu"),
        ("giao diện sau phản biện", look, "giaodien"),
    ]
    jobs = [j for j in jobs if not want or j[2] == want]
    if not jobs:
        sys.exit(f"Không có nhóm nào tên {want}. Xem README.md.")
    bad = n = 0

    def one(job):
        with sync_playwright() as p:
            try:
                return job[0], job[1](p)
            except Exception:
                import traceback

                return job[0], [
                    (False, "dừng giữa chừng", traceback.format_exc()[-700:])
                ]

    with ThreadPoolExecutor(3) as pool:
        for name, log in pool.map(one, jobs):
            fail = [x for x in log if not x[0]]
            n += len(log)
            bad += len(fail)
            print(f"{name}: {len(log) - len(fail)}/{len(log)} đạt")
            [print("  SAI", x[1], x[2]) for x in fail]
    print("Tổng", n, "sai", bad)
    sys.exit(bool(bad))

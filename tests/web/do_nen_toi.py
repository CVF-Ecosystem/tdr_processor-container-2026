"""Đo bảy trang dashboard_web/ ở nền sáng và nền tối: mục đang chọn, dòng đang rê, dòng đang có tiêu điểm, chữ số trong bảng.
Chỉ đo và ghi ra thư mục kết quả, không sửa gì trong repo. Dữ liệu tự tạo (kho thử "kho" của may_chu). Một trình duyệt.

    python -B do_nen_toi.py <thư mục kết quả>

Màu lấy từ điểm ảnh của ảnh chụp, nên nền chuyển màu và bóng đổ cũng được tính. Tỉ lệ là tỉ lệ tương phản WCAG giữa hai màu.
Thoát với mã 1 khi có điều bị gắn cờ hoặc khi một ca âm không bị bắt.

Công cụ thăm dò, chưa phải cổng kiểm. Giới hạn đã biết sau một lượt rà độc lập ngày 24/12/2026, sửa trước khi dùng lại ở dự án khác:
- Số "chữ" là tỉ lệ thấp nhất giữa MÀU CHỮ CỦA Ô và NỀN DÒNG trong mẫu đã đo. Phần tử con có màu chữ và nền riêng, như nhãn
  span.chip, chưa được đo. Ví dụ nhãn "Thiếu số liệu QC" nền tối là #f3c575 trên #382b12, khoảng 8,57:1, thấp hơn số bộ đo in ra.
  Cần thêm: đo từng phần tử có chữ với nền của chính nó, và một ca âm chỉ làm mờ chữ bên trong nhãn.
- Mục đang chọn chỉ được xét qua màu nền. Một mục chọn rõ nhờ vạch, viền hay chữ đậm mà nền giống mục bên cạnh sẽ bị báo nhầm.
  Cần thêm: một ca tốt giữ chỉ dấu chọn rõ dù hai nền giống nhau.
- Chỉ đo được "dòng có tiêu điểm". Bảng giữ lựa chọn độc lập sau khi tiêu điểm chuyển đi, và việc nhận lại dòng sau khi cuộn, chưa được đo.
- 1,10:1 là mức gợi ý để xem lại, không phải ngưỡng đạt. Chỉ dùng cho trang web; giao diện desktop cần bộ thử của dự án đó.
"""

import io
import json
import sys
from pathlib import Path
from statistics import median
from PIL import Image
from playwright.sync_api import sync_playwright
from kiem import Run

PAGES = (
    ("tổng quan", ""),
    ("tàu", "tab=vessels"),
    ("năng suất QC", "tab=cranes"),
    ("ngưng làm hàng", "tab=delays"),
    ("thị trường", "tab=market"),
    ("container", "tab=containers"),
    ("kế hoạch cầu bến", "tab=berthplan"),
)
MARKED = "[aria-current]:not([aria-current=false]), [aria-selected=true], [aria-pressed=true]"
NEAR = 1.10  # dưới mức này coi như hai màu gần trùng nhau. Mốc tạm để tách "khác" với "gần như không khác", chưa phải ngưỡng đạt.

GEOMETRY = """(sel) => [...document.querySelectorAll(sel)].map(el => {
  const r = el.getBoundingClientRect(), vis = r.width >= 16 && r.height >= 16 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth && getComputedStyle(el).visibility !== 'hidden';
  if (!vis) return null;
  const twin = [...el.parentElement.children].find(x => x !== el && x.tagName === el.tagName && !x.matches(sel) && x.getBoundingClientRect().height >= 16);
  const t = twin && twin.getBoundingClientRect();
  return { name: el.tagName.toLowerCase() + [...el.classList].map(c => '.' + c).join('') + ' "' + (el.getAttribute('aria-label') || el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 30) + '"',
    box: [r.left, r.top, r.width, r.height], twin: t ? [t.left, t.top, t.width, t.height] : null };
}).filter(Boolean)"""

TEXT = """() => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgb = c => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); return [...cx.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const out = { tables: [], cells: [] };
  for (const table of document.querySelectorAll('main table')) {
    const rows = [...table.querySelectorAll('tbody tr')].slice(0, 10), heads = [...table.querySelectorAll('thead th')];
    if (!rows.length) continue;
    const cols = [];
    for (let i = 0; i < heads.length; i++) {
      const cells = rows.map(r => r.children[i]).filter(Boolean), texts = cells.map(c => c.innerText.split('\\n')[0].trim()).filter(Boolean);
      // Một mã như số chuyến "126N" không phải số đo: đơn vị dính liền chỉ nhận dấu %, còn lại phải cách một khoảng trắng.
      const numeric = texts.filter(t => /\\d/.test(t) && /^[+\\-−]?[\\d.,\\s]*\\d(%| [^\\d\\s]{1,8})?$/.test(t)).length;
      if (!texts.length) continue;
      const s = getComputedStyle(cells[0]);
      cols.push({ head: heads[i].innerText.replace(/\\s+/g, ' ').trim(), sample: texts[0], numeric: numeric / texts.length >= .7, align: s.textAlign, headAlign: getComputedStyle(heads[i]).textAlign, tabular: s.fontVariantNumeric.includes('tabular-nums') });
    }
    out.tables.push({ title: (table.closest('.panel')?.querySelector('h2')?.innerText || '').trim(), cols });
    for (const r of rows.slice(0, 3)) for (const c of r.children) {
      const b = c.getBoundingClientRect(); if (!c.innerText.trim() || b.bottom > innerHeight || b.top < 0) continue;
      const rb = r.getBoundingClientRect(); out.cells.push({ text: c.innerText.split('\\n')[0].trim().slice(0, 16), color: rgb(getComputedStyle(c).color), at: [rb.left + 6, b.top + b.height / 2] });
    }
  }
  return out;
}"""


def lum(c):
    def f(v):
        return v / 3294.6 if v < 11 else ((v / 255 + 0.055) / 1.055) ** 2.4

    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return round((hi + 0.05) / (lo + 0.05), 2)


def shot(pg):
    return Image.open(io.BytesIO(pg.screenshot())).convert("RGB")


def px(img, x, y):
    """Median of a 3x3 block, so one stray pixel of an icon or a shadow edge does not decide."""
    pts = [
        img.getpixel(
            (
                min(img.width - 1, max(0, int(x) + i)),
                min(img.height - 1, max(0, int(y) + j)),
            )
        )
        for i in (-1, 0, 1)
        for j in (-1, 0, 1)
    ]
    return [int(median(p[k] for p in pts)) for k in range(3)]


def hexa(c):
    return "#%02x%02x%02x" % tuple(c)


def set_theme(r, want):
    if r.pg.evaluate("document.documentElement.dataset.theme || 'light'") != want:
        r.click("[data-act=theme]")
        r.pg.wait_for_timeout(120)
    assert (
        r.pg.evaluate("document.documentElement.dataset.theme || 'light'") == want
    ), "không đổi được nền"


def measure(r, q, theme, tamper=""):
    pg = r.pg
    r.go(q)
    set_theme(r, theme)
    if tamper:
        pg.add_style_tag(content=tamper)
    pg.mouse.move(2, 2)
    pg.wait_for_timeout(150)
    img = shot(pg)
    out = dict(marked=[], hover=None, focus=None, text=None, columns=[])
    for m in pg.evaluate(GEOMETRY, MARKED):
        x, y, w, h = m["box"]
        fill = px(img, x + 4, y + h / 2)
        behind = px(img, x - 4, y + h / 2) if x >= 6 else px(img, x + w / 2, y - 4)
        twin = (
            px(img, m["twin"][0] + 4, m["twin"][1] + m["twin"][3] / 2)
            if m["twin"]
            else None
        )
        out["marked"].append(
            dict(
                name=m["name"],
                fill=hexa(fill),
                behind=hexa(behind),
                vs_behind=ratio(fill, behind),
                lighter=lum(fill) > lum(behind),
                twin=hexa(twin) if twin else None,
                vs_twin=ratio(fill, twin) if twin else None,
            )
        )
    info = pg.evaluate(TEXT)
    out["columns"] = info["tables"]
    if info["cells"]:
        worst = min(
            (
                (
                    ratio(c["color"], px(img, *c["at"])),
                    c["text"],
                    hexa(c["color"]),
                    hexa(px(img, *c["at"])),
                )
                for c in info["cells"]
            ),
            key=lambda t: t[0],
        )
        out["text"] = dict(
            lowest=worst[0],
            cell=worst[1],
            color=worst[2],
            on=worst[3],
            cells=len(info["cells"]),
        )
    row = pg.locator("main tbody tr[tabindex]").first
    if (
        row.count()
        and row.bounding_box()
        and row.bounding_box()["y"] + row.bounding_box()["height"] < 768
    ):
        b = row.bounding_box()
        at = (b["x"] + 6, b["y"] + b["height"] / 2)
        base = px(img, *at)
        pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        pg.wait_for_timeout(150)
        hov = px(shot(pg), *at)
        pg.mouse.move(2, 2)
        pg.wait_for_timeout(100)
        out["hover"] = dict(
            base=hexa(base),
            hover=hexa(hov),
            vs_base=ratio(base, hov),
            lighter=lum(hov) > lum(base),
        )
        for _ in range(
            90
        ):  # tới dòng bằng phím Tab thật, để trình duyệt vẽ đúng viền tiêu điểm của bàn phím
            pg.keyboard.press("Tab")
            if pg.evaluate("document.activeElement.matches('main tbody tr[tabindex]')"):
                break
        if pg.evaluate("document.activeElement.matches('main tbody tr[tabindex]')"):
            pg.wait_for_timeout(120)
            f = pg.evaluate(
                "(() => { const e = document.activeElement, r = e.getBoundingClientRect(), s = getComputedStyle(e); return { box: [r.left, r.top, r.width, r.height], width: s.outlineWidth, style: s.outlineStyle, offset: s.outlineOffset }; })()"
            )
            x, y, w, h = f["box"]
            im2 = shot(pg)
            ring = px(im2, x + w / 2, y + 1)
            inside = px(im2, x + 6, y + h / 2)
            out["focus"] = dict(
                outline=f"{f['width']} {f['style']} offset {f['offset']}",
                ring=hexa(ring),
                row=hexa(inside),
                ring_vs_row=ratio(ring, inside),
                row_vs_plain=ratio(inside, base),
                same_as_hover=ratio(inside, hov) < 1.02 and ratio(ring, hov) < NEAR,
            )
            out["_focus_img"] = im2
    out["_img"] = img
    return out


def judge(key, theme, m):
    """The same rules for the real pages and for the deliberately broken ones."""
    flags = []
    for x in m["marked"]:
        if x["vs_behind"] < NEAR and (x["vs_twin"] is None or x["vs_twin"] < NEAR):
            flags.append(
                f"{key}: mục đang chọn gần trùng nền phía sau và mục bên cạnh ({x['vs_behind']}:1) {x['name']}"
            )
        if theme == "dark" and not x["lighter"] and x["vs_behind"] >= 1.02:
            flags.append(
                f"{key}: mục đang chọn tối hơn nền phía sau, chìm xuống ({x['vs_behind']}:1) {x['name']}"
            )
    if m["hover"] and m["hover"]["vs_base"] < NEAR:
        flags.append(
            f"{key}: dòng đang rê gần trùng dòng thường ({m['hover']['vs_base']}:1)"
        )
    if (
        m["hover"]
        and theme == "dark"
        and not m["hover"]["lighter"]
        and m["hover"]["vs_base"] >= 1.02
    ):
        flags.append(f"{key}: dòng đang rê tối hơn dòng thường")
    if m["focus"] and m["focus"]["ring_vs_row"] < 3:
        flags.append(
            f"{key}: viền tiêu điểm của dòng dưới 3:1 so với nền dòng ({m['focus']['ring_vs_row']}:1)"
        )
    if m["focus"] and m["focus"]["same_as_hover"]:
        flags.append(f"{key}: dòng có tiêu điểm trông giống dòng đang rê")
    if m["text"] and m["text"]["lowest"] < 4.5:
        flags.append(
            f"{key}: chữ trong bảng dưới 4,5:1, tính bằng màu chữ của ô so với nền dòng ({m['text']['lowest']}:1) ô \"{m['text']['cell']}\""
        )
    for t in m["columns"]:
        for c in t["cols"]:
            if c["numeric"] and (
                c["align"] not in ("right", "end") or not c["tabular"]
            ):
                flags.append(
                    f"{key}: cột số \"{c['head']}\" căn {c['align']}, tabular-nums {c['tabular']}"
                )
    return flags


BROKEN = (  # mỗi dòng làm hỏng một thứ ở trang Tàu nền tối; phép đo phải nêu đúng thứ đó
    (
        "mục đang chọn tô màu thẻ, tối hơn thanh menu",
        "nav.side a[aria-current=page]{background:var(--card)!important;color:var(--ink)!important;box-shadow:none!important}",
        "chìm xuống",
    ),
    (
        "mục đang chọn trùng mục bên cạnh",
        "nav.side a{background:var(--face)!important;color:var(--ink)!important;box-shadow:none!important}",
        "gần trùng nền phía sau",
    ),
    (
        "dòng rê trùng dòng thường",
        "tbody tr:hover{background:var(--card)!important}",
        "dòng đang rê gần trùng",
    ),
    (
        "viền tiêu điểm trùng nền dòng",
        "tr[tabindex]:focus-visible{outline-color:var(--card)!important}",
        "viền tiêu điểm",
    ),
    ("chữ trong bảng mờ", "td{color:#3a4466!important}", "chữ trong bảng dưới"),
    (
        "cột số căn trái, bỏ tabular-nums",
        "body{font-variant-numeric:normal!important}td{text-align:left!important}",
        "cột số",
    ),
)


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    flags = []
    negative = {}
    with sync_playwright() as p:
        r = Run(p, "kho")
        for theme in ("light", "dark"):
            for name, q in PAGES:
                m = measure(r, q, theme)
                key = f"{theme} · {name}"
                if theme == "dark" and q in ("tab=vessels", "tab=cranes", "tab=delays"):
                    m["_img"].save(folder / f"toi-{q[4:]}.png")
                    if "_focus_img" in m:
                        m["_focus_img"].save(folder / f"toi-{q[4:]}-tieu-diem.png")
                m.pop("_img")
                m.pop("_focus_img", None)
                result[key] = m
                flags += judge(key, theme, m)
        for (
            what,
            css,
            expect,
        ) in BROKEN:  # Ca âm: làm hỏng có chủ ý, phép đo phải báo đúng điều bị hỏng
            bad = measure(r, "tab=vessels", "dark", css)
            got = judge("ca âm", "dark", bad)
            negative[what] = any(expect in g for g in got)
        log = r.end()
    result["ca âm (làm hỏng có chủ ý, phải bắt được)"] = negative
    result["điều bị gắn cờ"] = flags
    result["lỗi JavaScript hoặc gọi ra ngoài"] = [x for x in log if not x[0]]
    (folder / "ket_qua.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    for key, m in result.items():
        if not isinstance(m, dict) or "marked" not in m:
            continue
        mk = "; ".join(
            f"{x['name'].split(' ')[0]} {x['vs_behind']}"
            + ("" if x["lighter"] else "↓")
            + (f"/{x['vs_twin']}" if x["vs_twin"] else "")
            for x in m["marked"]
        )
        print(
            f"{key}\n   đang chọn (so nền sau/so mục bên cạnh): {mk or 'không có'}\n   rê: {m['hover'] and m['hover']['vs_base']} · tiêu điểm: {m['focus'] and (m['focus']['ring_vs_row'], m['focus']['outline'])} · màu chữ của ô so với nền dòng, thấp nhất trong {m['text'] and m['text']['cells']} ô đã đo: {m['text'] and (m['text']['lowest'], m['text']['cell'])}"
        )
    print("Ca âm:", negative)
    print(f"Gắn cờ {len(flags)}:")
    [print("  -", f) for f in flags]
    return bool(flags) or not all(negative.values())


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(Path(sys.argv[1])))

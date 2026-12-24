"""Per-report QC productivity. Work from original clocks and reason codes.

Stop 2 alone feeds the Delay column in several workbook layouts. Never subtract
that column on top of the time records. Work with seconds, not rounded hours.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta
from math import isfinite
import re

QC_CODES = ("GC01", "GC02", "GW01", "GW02", "GW03", "GW04", "GW05")
_DAY = 86400
# The extractor rounds each reported duration to 0.01 hours.
_TOL = 19
# Read responsibility from the Stop block, even when the remark is blank.
_CODES = {
    "a": "Sự cố cẩu QC",
    "b": "Sự cố RTG hoặc thiết bị khác",
    "c": "Sự cố hệ thống TOS",
    "e": "Tai nạn (e)",
    "f": "Điều chỉnh vị trí tàu",
    "g": "Kế hoạch khai thác cảng",
    "h": "Thiếu xe hoặc va chạm (h)",
    "i": "Theo yêu cầu của tàu",
    "j": "Kẹt khóa xoay",
    "k": "Sai sơ đồ xếp hoặc thiếu container",
    "l": "Chờ xác nhận container hư hỏng",
    "m": "Chờ hàng",
    "n": "Chờ danh sách xếp hàng",
    "w": "Thời tiết xấu",
}


def crane_key(raw):
    label = str(raw or "").strip().upper()
    match = re.fullmatch(r"(G[CW])\s*[-.]?\s*(\d{1,2})", label)
    return f"{match[1]}{int(match[2]):02}" if match else (label or "Chưa rõ cẩu")


def _legend_d(ws):
    """The same reason code meant Power cut on early forms, then Stop."""
    if hasattr(ws, "iter_rows"):
        for (value,) in ws.iter_rows(min_col=2, max_col=2, values_only=True):
            if not isinstance(value, str):
                continue
            match = re.search(r"\(\s*d\s*\)\s*(power\s+cut|stop)\b", value, re.I)
            if match:
                return "Mất điện (d)" if match[1].lower().startswith("power") else "Ngưng làm hàng (d)"
    return "Mã d chưa có chú giải"


def _reason(d, legend_d):
    remark = str(d.get("Remark") or "").strip().lower()
    code = str(d.get("Error Code") or "").strip().lower()
    # Some forms enter "(m) ..." rather than "m".
    marker = re.match(r"^\(?\s*([a-nw])(?:\s*\)|[\s.:/-]|$)", remark)
    if marker and not code:
        code = marker[1]
    if not code and d.get("Error Type") == "Other/Force Majeure":
        code = "w"
    group = re.fullmatch(r"stop\s*-?\s*([123])", str(d.get("Stop Category", "")).strip(), re.I)
    number = int(group[1]) if group else None
    return (legend_d if code == "d" else _CODES.get(code, "Chưa ghi lý do")), number


def _clock(t):
    if not isinstance(t, (datetime, time)):
        return None
    return t.hour * 3600 + t.minute * 60 + t.second


def _second(t):
    return t.toordinal() * _DAY + _clock(t) if isinstance(t, datetime) else None


def _reported(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return round(n * 3600) if isfinite(n) and n >= 0 else None


def _calendar(ws):
    # Only attach original dates to a uniquely matching QC and pair of clocks.
    dates = defaultdict(set)
    if ws is not None:
        rows = ws.iter_rows(min_col=2, max_col=4, values_only=True) if hasattr(ws, 'iter_rows') else ws
        for cells in rows:
            crane, a, b = cells
            if isinstance(a, datetime) and isinstance(b, datetime):
                dates[crane_key(crane), _clock(a), _clock(b)].add((_second(a), _second(b)))
    return dates


def _window(q, crane, dates, intervals, issues):
    start, end = q.get("Start Time"), q.get("End Time")
    a, b = _clock(start), _clock(end)
    reported = _reported(q.get("Gross working (hrs)"))
    if a is None or b is None:
        if intervals or not reported:
            issues.add("Thiếu giờ bắt đầu hoặc kết thúc của cẩu")
        return 0, reported or 0
    pairs = dates.get((crane, a, b), set())
    if isinstance(start, datetime) and isinstance(end, datetime):
        pairs = {(_second(start), _second(end))}
    if len(pairs) == 1:
        left, right = next(iter(pairs))
        gross = right - left
    else:
        gross = (b - a) % _DAY
        if reported and reported > gross:
            gross += round((reported - gross) / _DAY) * _DAY
        left = a
        if intervals:
            first, last = min(x[0] for x in intervals), max(x[1] for x in intervals)
            # A report spanning midnight may start the preceding day. Use the
            # clocks only when exactly one possible shift covers all records.
            left = a + ((first - a) // _DAY) * _DAY
            if last > left + gross or last <= left + gross - _DAY:
                issues.add("Cần đối chiếu ngày làm hàng của cẩu")
    if gross <= 0 or (reported and abs(gross - reported) > _TOL):
        issues.add("Giờ Gross không khớp giờ bắt đầu và kết thúc")
    return left, max(gross, 0)


def _prepare(d, issues, legend_d):
    start, end = _second(d.get("From Time")), _second(d.get("To Time"))
    if d.get("Invalid Duration") or (d.get("Duration (hrs)") or 0) < 0:
        issues.add("Giờ ngưng làm hàng âm")
        if start is None or end is None:
            issues.add("Thiếu hoặc sai giờ ngưng làm hàng")
        return None
    duration = _reported(d.get("Duration (hrs)"))
    if start is None or end is None or end <= start:
        issues.add("Thiếu hoặc sai giờ ngưng làm hàng")
        return None
    if duration is not None and abs(end - start - duration) > _TOL:
        issues.add("Thời lượng ngưng không khớp giờ ghi nhận")
    return start, end, *_reason(d, legend_d), d.get("Stop Category")


def _stops(crane, intervals, left, gross, issues):
    # Merge intersecting records, never adjacent but distinct occurrences.
    merged = []
    for a, b, label, number, _ in sorted(intervals, key=lambda x: x[:2]):
        start, end = max(a, left), min(b, left + gross)
        if end <= start:
            continue
        if merged and start < merged[-1][1]:
            prev = merged[-1]
            prev[1] = max(end, prev[1])
            if label != prev[2]:
                prev[2] = "Nhiều nguyên nhân trùng giờ"
            if number != prev[3]:
                prev[3] = None
        else:
            merged.append([start, end, label, number])
    if any(number is None for _, _, _, number in merged):
        issues.add("Cần đối chiếu nhóm ngưng làm hàng")
    if sum(b-a for a,b,_,_ in merged) >= gross:
        issues.add("Không còn giờ Net vận hành hợp lệ")
    return [dict(crane=crane, kind=kind, hours=(b-a)/3600, group=number)
            for a,b,kind,number in merged]


def _total_seconds(value, epoch):
    """Read an Excel duration without dropping whole days or rounding to hours."""
    if isinstance(value, timedelta):
        return round(value.total_seconds())
    if isinstance(value, time):
        return _clock(value)
    if isinstance(value, datetime) and value.year in (1900, 1904):
        from openpyxl.utils.datetime import to_excel
        return round(to_excel(value, epoch) * _DAY)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return round(value * _DAY)
    return None


def _block_total_issue(ws, crane, intervals):
    """A blank/zero Delay is not evidence. Require each recorded Stop subtotal."""
    missing = "Kiểm tra Total stop từng nhóm của cẩu"
    if not hasattr(ws, "iter_rows"):
        return missing
    expected = defaultdict(int)
    for start, end, _, group, _ in intervals:
        expected[group] += end - start
    if not expected or None in expected:
        return missing
    header_pending = False
    start = None
    hours = None
    group = None
    seen = set()
    for row_no, row in enumerate(ws.iter_rows(min_col=2, values_only=True), 1):
        label = str(row[0] or "").strip().casefold()
        if start is None:
            if header_pending:
                names = [i for i, v in enumerate(row) if crane_key(v) == crane]
                if len(names) != 1:
                    return missing
                start = names[0]
            header_pending = "delay times record" in label
            continue
        if label.startswith("break time"):
            break
        match = re.match(r"stop\s*-?\s*([123])\b", label)
        if match:
            group = int(match[1])
            markers = [(i, str(row[i] or "").strip().casefold())
                       for i in range(start, min(start + 5, len(row)))]
            keys = [(i, key) for i, key in markers if key in ("from", "to", "hours")]
            if [key for _, key in keys[:3]] == ["from", "to", "hours"] and keys[0][0] == start:
                hours = keys[2][0]
        elif label.startswith("total stop") and group:
            if hours is None or group in seen:
                return missing
            seconds = _total_seconds(row[hours], ws.parent.epoch)
            if seconds is None:
                if group in expected or row[hours] is not None:
                    return missing
            elif seconds < 0 or abs(seconds - expected.get(group, 0)) > _TOL:
                address = ws.cell(row_no, hours + 2).coordinate
                return (f"Stop {group} có {expected.get(group, 0)/60:g} phút theo chi tiết, "
                        f"ô {address} ghi {seconds/60:g} phút. Kiểm tra công thức Total stop")
            seen.add(group)
            group = None
    return "" if expected.keys() <= seen else missing


def _delay_headers(ws):
    # A wrong code in the heading matters even if there are no stop entries.
    if not hasattr(ws, "iter_rows"):
        return
    for (cell,) in ws.iter_rows(min_col=2, max_col=2):
        if "delay times record" in str(cell.value).casefold() and cell.row < ws.max_row:
            for header in ws[cell.row + 1]:
                code = str(header.value or "").strip().upper()
                if re.fullmatch(r"[A-Z]{1,5}[ .-]*\d{1,3}", code):
                    yield crane_key(code)
            return


def _report_checks(qc, delays, info, ws):
    issues = set()
    codes = {crane_key(row.get("QC No.")) for row in (*qc, *delays)}
    codes.update(_delay_headers(ws))
    for key in codes:
        if key not in QC_CODES:
            issues.add(f"Mã {key} không có trong 7 cẩu của cảng. Kiểm tra mã trong Excel rồi nhập lại")
    total = info.get("Grand Total Conts")
    if qc and total and total > 0:
        count = sum((q.get("Total Conts") or 0) for q in qc if crane_key(q.get("QC No.")) in QC_CODES)
        if abs(count - total) * 100 > 2 * total:
            issues.add(f"Tổng 7 cẩu {count} container lệch hơn 2% so với tổng tàu {total} container")
    atd = info.get("ATD")
    if isinstance(atd, datetime):
        for d in delays:
            start = d.get("From Time")
            if isinstance(start, datetime) and start > atd:
                issues.add(f"{crane_key(d.get('QC No.'))} ngưng lúc {start:%d/%m/%Y %H:%M}, sau ATD {atd:%d/%m/%Y %H:%M}")
    return issues


def build_qc(qc, delays, ws=None, info=None):
    """Return (QC rows, stop rows) for one report. Exclude rows with review from KPI."""
    qc = [q for q in qc if crane_key(q.get("QC No.")) != "GS"]
    delays = [d for d in delays if crane_key(d.get("QC No.")) != "GS"]
    checks = _report_checks(qc, delays, info or {}, ws)
    dates = _calendar(ws)
    legend_d = _legend_d(ws)
    cranes, events = defaultdict(list), defaultdict(list)
    for q in qc:
        cranes[crane_key(q.get("QC No."))].append(q)
    for d in delays:
        events[crane_key(d.get("QC No."))].append(d)
    rows, stops = [], []
    for crane, group in cranes.items():
        issues = checks.copy()
        if crane == "Chưa rõ cẩu" or len(group) > 1:
            issues.add("Mã cẩu thiếu hoặc lặp trong cùng báo cáo")
        q = group[0]
        records = events.pop(crane, [])
        intervals = [x for d in records if (x := _prepare(d, issues, legend_d))]
        left, gross = _window(q, crane, dates, intervals, issues)
        if (q.get("Delay times (hrs)") or 0) < 0:
            issues.add("Giờ ngưng của cẩu âm")
        reported = _reported(q.get("Delay times (hrs)"))
        total = sum(b-a for a,b,*_ in intervals)
        stop2 = sum(b-a for a,b,_,_,k in intervals if k == "Stop - 2")
        detail = _stops(crane, intervals, left, gross, issues)
        unique = round(sum(d["hours"] for d in detail)*3600)
        if "Delay times (hrs)" in q and reported in (None, 0) and intervals:
            issue = _block_total_issue(ws, crane, intervals)
            if issue:
                issues.add("Giờ ngưng của cẩu không khớp bảng chi tiết. " + issue)
        elif reported is not None and min(abs(reported-n) for n in (total, stop2, unique)) > _TOL:
            issues.add("Giờ ngưng của cẩu không khớp bảng chi tiết")
        stops.extend(detail)
        moves = q.get("Total Conts")
        if not isinstance(moves, (int,float)) or not isfinite(moves) or moves < 0:
            moves = None
            issues.add("Thiếu sản lượng cẩu")
        excluded = sum(round(d["hours"] * 3600) for d in detail if d["group"] in (2, 3))
        rows.append(dict(crane=crane, conts=moves, gross=gross/3600, review=". ".join(sorted(issues)),
                         excluded=excluded/3600 if not issues else None,
                         net=(gross-excluded)/3600 if not issues else None,
                         allStopped=unique/3600 if not issues else None,
                         driving=(gross-unique)/3600 if not issues else None))
    # Unmatched records must remain visible. G2 holds the corresponding QC comparison.
    for crane, records in events.items():
        for d in records:
            label, number = _reason(d, legend_d)
            stops.append(dict(crane=crane, kind=label,
                              hours=(_reported(d.get("Duration (hrs)")) or 0)/3600,
                              group=number))
    return rows, stops

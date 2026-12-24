"""Editable TDR inputs and the cached durations consumed by the local importer.

The caller supplies an in-memory data_only worksheet. No workbook is saved here.
Only direct TDR references are followed. Excel expressions are never executed.
"""
from datetime import datetime, time, timedelta
import re

from openpyxl.cell.cell import MergedCell
from openpyxl.formula import Tokenizer
from openpyxl.utils import column_index_from_string, range_boundaries

import config
from utils.excel_utils import find_label_row_col, parse_excel_datetime
from utils.qc_times import QC_CODES, _total_seconds, crane_key


_VESSEL = {
    "Vessel Name": "Tên tàu",
    "Voyage": "Số chuyến",
    "ATB_str": "Cập cầu (ATB)",
    "Gangway Secured_str": "Đặt cầu thang (Gangway)",
    "Commenced Discharge_str": "Bắt đầu dỡ",
    "Completed Discharge_str": "Kết thúc dỡ",
    "Commenced Loading_str": "Bắt đầu xếp",
    "Completed Loading_str": "Kết thúc xếp",
    "Lashing Finished_str": "Hoàn tất chằng buộc",
    "ATD_str": "Rời cầu (ATD)",
    "ETB_str": "Dự kiến cập cầu (ETB)",
    "ETD_str": "Dự kiến rời cầu (ETD)",
}
_COUNTS = {"dis_conts": "Dỡ", "load_conts": "Xếp", "shifting_conts": "Đảo chuyển"}
_STOP = ("Do cảng", "Do hãng tàu", "Bất khả kháng")


def _display(value):
    if isinstance(value, (datetime, time)):
        fmt = "%d/%m/%Y " if isinstance(value, datetime) else ""
        return value.strftime(fmt + ("%H:%M:%S" if value.second else "%H:%M"))
    return "" if value is None else str(value)


def _parse(cell, value, kind):
    if not isinstance(value, str):
        raise ValueError(f"Ô {cell} cần nhập bằng chữ hoặc số.")
    value = value.strip()
    if kind == "event" and not value:
        return None
    if not value or len(value) > 128 or value[0] in "=+-@" or not value.isprintable():
        raise ValueError(f"Giá trị không hợp lệ ở ô {cell}. Không nhập công thức.")
    if kind == "crane":
        code = crane_key(value)
        if code not in QC_CODES:
            raise ValueError(f"Ô {cell} cần mã GC01, GC02 hoặc GW01 đến GW05.")
        return code
    if kind == "count":
        if not re.fullmatch(r"[0-9]{1,8}", value):
            raise ValueError(f"Ô {cell} cần số container nguyên không âm.")
        return int(value)
    if kind in ("stamp", "event"):
        for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                pass
        raise ValueError(f"Ô {cell} cần ngày và giờ, ví dụ 25/06/2026 14:30.")
    return value


def _locate(ws, label, limit, col="B", start=1):
    return find_label_row_col(ws, label, specific_col_letter=col, start_row=start,
                              max_search_rows=limit, partial_match=True)[0]


def _blocks(ws, row, last_col):
    markers = [(str(ws.cell(row, col).value or "").strip().lower(), col)
               for col in range(3, last_col + 1)]
    markers = [(k, c) for k, c in markers if k in {"from", "to", "hours"}]
    return [(a, b, c) for (k, a), (l, b), (m, c) in zip(markers, markers[1:], markers[2:])
            if (k, l, m) == ("from", "to", "hours") and c-a <= 4]


def _qc_rows(ws):
    top = _locate(ws, config.LABEL_CRANES_PRODUCTIVITY, config.MAX_SEARCH_ROWS_QC_HEADER, None)
    if not top:
        return
    header = top + config.QC_HEADER_ROW_1_OFFSET
    sub = top + config.QC_HEADER_ROW_2_OFFSET
    rows = [[str(c.value or "").strip().lower() for c in ws[r]] for r in (header, sub)]
    cols = {}
    for name, variants in config.QC_PRODUCTIVITY_HEADER_VARIANTS.items():
        for row in rows if name in _COUNTS else rows[:1]:
            match = next((row.index(v) + 1 for v in variants if v in row), None)
            if match:
                cols[name] = match
                break
    if "qc_no" not in cols:
        return
    first = sub + 1 if any(rows[1]) else header + config.QC_DATA_START_ROW_OFFSET_FROM_H1
    for r in range(first, ws.max_row + 1):
        cells = {name: ws.cell(r, c) for name, c in cols.items()}
        code = str(cells["qc_no"].value or "").upper().strip()
        if code.startswith(("TOTAL", "OPEN/CLOSE", "OPEN / CLOSE", "QC NO", "*", "BREAK TIME", "STOP -")):
            return
        if code != "GS" and any(cells[k].value is not None for k in ("start_time", "end_time") if k in cells):
            yield cells


def _reference(ws, cell):
    # Some headings reference an intermediate display table, e.g. C55 → C50 → B44.
    formulas = getattr(ws, "_tdr_formulas", {})
    ref = cell.coordinate
    seen = set()
    while ref not in seen:
        seen.add(ref)
        match = re.fullmatch(r"=\s*\$?([A-Z]{1,3})\$?(\d+)\s*", str(formulas.get(ref)), re.I)
        if not match:
            return ref if ref != cell.coordinate else None
        ref = match[1].upper() + match[2]
    return None


def vessel_cells(ws):
    cells = {}
    for key in _VESSEL:
        row = _locate(ws, config.VESSEL_INFO_LABELS[key], config.MAX_SEARCH_ROWS_VESSEL_INFO,
                      config.VESSEL_INFO_LABEL_COL_LETTERS[key])
        if row:
            cells[key] = ws[config.VESSEL_INFO_VALUE_COL_LETTERS[key] + str(row)]
    return cells


def _layout(ws):
    editable, spans, links = {}, [], {}
    qc = list(_qc_rows(ws))

    def add(cell, group, label, kind):
        if not isinstance(cell, MergedCell) and cell.coordinate not in getattr(ws, "_tdr_formulas", {}):
            editable[cell.coordinate] = (group, label, kind)

    vessel = vessel_cells(ws)
    for key, cell in vessel.items():
        add(cell, "Chuyến tàu", _VESSEL[key], "stamp" if key.endswith("_str") else "text")

    total_row = _locate(ws, config.LABEL_GRAND_TOTAL_IN_CONTAINER_SUMMARY, ws.max_row)
    if total_row:
        total = ws[config.CONTAINER_SUMMARY_ROW_TOTAL_CONTS_COL_LETTER + str(total_row)]
        if total.coordinate not in getattr(ws, "_tdr_formulas", {}):
            add(total, "Hàng hóa", "Grand Total (container)", "count")

    def span(group, start, total, block):
        hours = block[2]
        events = []
        for r in range(start, total):
            left, right, duration = [ws.cell(r, col) for col in block]
            if str(left.value).strip().lower() == "from":
                continue
            if left.value is None and right.value is None and not duration.value:
                continue
            if left.value is None and right.value is None and duration.value == time():
                continue
            events.append((left, right, duration))
            add(left, group, f"Dòng {r} · Từ", "event")
            add(right, group, f"Dòng {r} · Đến", "event")
        if events:
            spans.append((ws.cell(total, hours), events))

    top = _locate(ws, config.LABEL_BREAK_TIME_SUMMARY_VESSEL, ws.max_row)
    if top:
        total = _locate(ws, "Total stop", 20, start=top + 1)
        if total:
            blocks = _blocks(ws, top + 1, min(ws.max_column, 16))
            if len(blocks) != 2:
                blocks = [(i-2, i-1, i) for i in map(column_index_from_string, (
                    config.BREAK_TIME_DISCHARGE_COL_LETTER, config.BREAK_TIME_LOADING_COL_LETTER))]
            for name, block in zip(("dỡ", "xếp"), blocks):
                span("Ngưng làm hàng · " + name, top + 1, total, block)

    for cells in qc:
        code = cells["qc_no"]
        group = f"QC · {code.value or 'Chưa rõ cẩu'} · dòng {code.row}"
        add(code, group, "Mã cẩu", "crane")
        for key, label in (("start_time", "Bắt đầu"), ("end_time", "Kết thúc")):
            if key in cells:
                add(cells[key], group, label, "stamp")
        for key, label in _COUNTS.items():
            if key in cells:
                add(cells[key], group, label + " (container)", "count")
        if not _COUNTS.keys() & cells.keys() and "total_conts_qc_reported" in cells:
            add(cells["total_conts_qc_reported"], group, "Sản lượng (container)", "count")

    top = _locate(ws, config.LABEL_DELAY_TIMES_RECORD, config.MAX_SEARCH_ROWS_DELAY_HEADER, None)
    if top:
        head = top + config.DELAY_QC_HEADER_ROW_OFFSET
        blocks = []
        for r in range(head + 1, min(head + 5, ws.max_row) + 1):
            blocks = _blocks(ws, r, ws.max_column)
            if blocks:
                break
        if not blocks:
            blocks = [tuple(column_index_from_string(col[key]) for key in
                            ("from_col_letter", "to_col_letter", "hours_col_letter"))
                      for col in config.DELAY_QC_COLUMN_BLOCKS]
        for block in blocks:
            code = ws.cell(head, block[0])
            name = str(code.value or "").strip().upper()
            if name in {"GS", "REMARK", "REMARKS", "0"}:
                continue
            pos = head + 1
            n = len(spans)
            for i, spec in enumerate(config.DELAY_STOP_CATEGORIES.values()):
                start = _locate(ws, spec["label"], config.MAX_SEARCH_ROWS_DELAY_STOP_LABEL, start=pos)
                if not start:
                    continue
                total = _locate(ws, config.LABEL_TOTAL_STOP_IN_DELAY_TABLE, ws.max_row, start=start + 1)
                if not total:
                    break
                span(f"{name or 'Chưa rõ cẩu'} · {_STOP[i]} (Stop {i+1})", start, total, block)
                pos = total + 1
            if name or len(spans) > n:
                ref = _reference(ws, code)
                if ref in editable and editable[ref][2] == "crane":
                    links[code.coordinate] = ref
                else:
                    add(code, "Ngưng làm hàng · mã cẩu", f"Mã cẩu tại {code.coordinate}", "crane")
    return editable, spans, links, qc, vessel


def fields(ws):
    """Return editable input cells, never a productivity or summary formula."""
    return [dict(key=addr, cell=addr, group=group, label=label, value=_display(ws[addr].value))
            for addr, (group, label, _) in _layout(ws)[0].items()]


def apply_edits(ws, changes):
    """Validate the complete edit before changing the in-memory worksheet."""
    editable, spans, links, qc, vessel = _layout(ws)
    if not isinstance(changes, dict) or not changes or set(changes) - editable.keys():
        raise ValueError("Chọn ít nhất một ô đầu vào trong danh sách được phép sửa.")
    pending = {addr: _parse(addr, value, editable[addr][2]) for addr, value in changes.items()}

    formulas = getattr(ws, "_tdr_formulas", {})

    def propagate_references():
        # Only plain same-sheet references are copied; no Excel expression is run.
        progress = True
        while progress:
            progress = False
            for target, formula in formulas.items():
                match = re.fullmatch(r"=\s*\$?([A-Z]{1,3})\$?(\d+)\s*", str(formula), re.I)
                if not match:
                    continue
                source = match[1].upper() + match[2]
                if source in pending and target not in pending:
                    pending[target] = pending[source]
                    progress = True

    propagate_references()

    def value(cell):
        return pending.get(cell.coordinate, cell.value)

    def changed(*cells):
        return any(c is not None and c.coordinate in pending for c in cells)

    def duration(left, right, optional=False):
        a, b = value(left), value(right)
        if optional and a is None and b is None:
            return timedelta()
        if not isinstance(a, datetime) or not isinstance(b, datetime):
            raise ValueError(f"Nhập đủ ngày và giờ ở {left.coordinate} và {right.coordinate}; "
                             "giờ không có ngày cần được xác nhận, kể cả dòng khác đang tính lại.")
        if b < a or (b == a and not optional):
            raise ValueError(f"Kiểm tra thứ tự ngày giờ ở {left.coordinate} và {right.coordinate}.")
        return b - a

    for target, ref in links.items():
        if ref in pending:
            pending[target] = pending[ref]
    bounds = (vessel.get("ATB_str"), vessel.get("ATD_str"))
    atb, atd = (parse_excel_datetime(value(c)) if c is not None else None for c in bounds)
    for total, events in spans:
        recalculate = any(changed(a, b) for a, b, _ in events)
        if not recalculate and not changed(*bounds):
            continue
        hours = timedelta()
        for left, right, cell in events:
            for endpoint in (left, right):
                stamp = value(endpoint)
                if not isinstance(stamp, datetime):
                    continue
                if ((isinstance(atb, datetime) and stamp < atb)
                        or (isinstance(atd, datetime) and stamp > atd)):
                    raise ValueError(f"Giờ ngưng ở ô {endpoint.coordinate} nằm ngoài thời gian "
                                     "từ cập cầu (ATB) đến rời cầu (ATD). Kiểm tra lại ngày và giờ.")
            if not recalculate:
                continue
            if left.value is None and right.value is None and not changed(left, right):
                # The form can supply a duration without either timestamp.
                seconds = _total_seconds(cell.value, ws.parent.epoch)
                if seconds is None or seconds < 0:
                    raise ValueError(f"Kiểm tra số giờ ngưng ở {cell.coordinate} hoặc nhập đủ "
                                     f"ngày giờ ở {left.coordinate} và {right.coordinate}.")
                hours += timedelta(seconds=seconds)
                continue
            interval = duration(left, right, optional=True)
            hours += interval
            if changed(left, right):
                pending[cell.coordinate] = interval
        if recalculate:
            pending[total.coordinate] = hours

    propagate_references()
    for row in qc:
        start, end = row.get("start_time"), row.get("end_time")
        if changed(start, end) and "gross_working_reported" in row:
            if start is None or end is None:
                raise ValueError("Không tìm thấy đủ cột bắt đầu và kết thúc cẩu.")
            pending[row["gross_working_reported"].coordinate] = duration(start, end)
        counts = [row[k] for k in _COUNTS if k in row]
        if changed(*counts) and "total_conts_qc_reported" in row:
            pending[row["total_conts_qc_reported"].coordinate] = sum(int(value(c) or 0) for c in counts)
        delay = row.get("delay_times_reported")
        if delay is not None:
            ref = _reference(ws, delay)
            if ref in pending and any(t.coordinate == ref for t, _ in spans):
                pending[delay.coordinate] = pending[ref]
    propagate_references()
    # Reject dependent expressions that cannot be safely recalculated. A stale
    # cached value must never silently survive a correction.
    for target, formula in formulas.items():
        if re.fullmatch(r"=\s*\$?[A-Z]{1,3}\$?\d+\s*", str(formula), re.I):
            continue
        if target in pending:
            raise ValueError(f"Không thể tính an toàn công thức ở ô {target}. Sửa Excel gốc rồi nhập lại.")
        try:
            tokens = Tokenizer(formula).items
            for token in tokens:
                if token.type == "FUNC" and token.value.rstrip("(").upper() in {"INDIRECT", "OFFSET"}:
                    raise ValueError
                if token.type != "OPERAND" or token.subtype != "RANGE":
                    continue
                ref = token.value.replace("$", "")
                if "!" in ref:
                    sheet, ref = ref.rsplit("!", 1)
                    if sheet.strip("'") != ws.title:
                        raise ValueError
                lo_col, lo_row, hi_col, hi_row = range_boundaries(ref)
                if None in (lo_col, lo_row, hi_col, hi_row):
                    raise ValueError
                for addr in pending:
                    cell = ws[addr]
                    if lo_col <= cell.column <= hi_col and lo_row <= cell.row <= hi_row:
                        raise ValueError
        except Exception as exc:
            raise ValueError(f"Không thể tính an toàn công thức phụ thuộc ở ô {target}. "
                             "Sửa Excel gốc rồi nhập lại.") from exc
    for addr in pending:
        if isinstance(ws[addr], MergedCell):
            raise ValueError(f"Ô {addr} nằm trong vùng gộp. Hãy sửa tệp Excel gốc.")
    for addr, new in pending.items():
        ws[addr].value = new

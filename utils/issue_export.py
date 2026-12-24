"""Export a human-readable checklist, separate from the original TDR workbooks."""

import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


_COLUMNS = (
    ("filename", "Tệp Excel", 30),
    ("vessel", "Tàu", 20),
    ("voyage", "Chuyến", 12),
    ("scope", "Hạng mục", 16),
    ("reason", "Nội dung cần kiểm tra", 39),
    ("location", "Vị trí trong tệp", 23),
    ("hint", "Cách xử lý", 38),
    ("effect", "Ảnh hưởng đến báo cáo", 28),
    ("path", "Đường dẫn tệp gốc", 42),
)
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _text(cell, value):
    text = _INVALID_XML.sub("�", str(value or ""))
    # openpyxl would silently truncate text longer than Excel's cell limit.
    if len(text) > 32767:
        raise ValueError("Nội dung một ô vượt quá 32.767 ký tự. Không thể xuất đầy đủ.")
    cell.value = text
    # A filename or remark that begins with '=' is still a literal string.
    cell.data_type = "s"
    return text


def _populate(sheet, issues):
    sheet.title = "Cần kiểm tra"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B4"
    sheet.auto_filter.ref = f"A3:I{len(issues) + 3}"
    sheet.print_title_rows = "1:3"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.row_dimensions[1].height = 32
    sheet.row_dimensions[2].height = 32
    sheet.row_dimensions[3].height = 30
    count = len(issues)
    for area, title, size, foreground, background in (
        ("A1:C1", f"TDR   •   {count} mục cần kiểm tra", 15, "FFFFFF", "183655"),
        ("D1:I1", f"Xuất lúc {datetime.now():%H:%M ngày %d/%m/%Y}", 11, "FFFFFF", "183655"),
        ("A2:E2", "Sửa trong ứng dụng và lưu, hoặc sửa tệp TDR gốc rồi nhập lại.", 11, "183655", "E7F1FA"),
        ("F2:I2", "Danh sách này chỉ dùng để tra cứu. Không nhập lại tệp này.", 11, "80440A", "FFF1DA"),
    ):
        sheet.merge_cells(area)
        header = sheet[area.split(":")[0]]
        _text(header, title)
        header.font = Font(name="Calibri", size=size, bold=size > 11, color=foreground)
        header.fill = PatternFill("solid", fgColor=background)
        header.alignment = Alignment(vertical="center", wrap_text=True, indent=1)

    for col, (_, label, width) in enumerate(_COLUMNS, 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
        cell = sheet.cell(3, col)
        _text(cell, label)
        cell.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="29577B")
        cell.alignment = Alignment(vertical="center", indent=1)

    regular = Font(name="Calibri", size=11, color="192C3F")
    emphasis = Font(name="Calibri", size=11, color="844007", bold=True)
    alignment = Alignment(vertical="top", wrap_text=True, horizontal="left")
    bands = [PatternFill("solid", fgColor=rgb) for rgb in ("FFFFFF", "ECF3F8")]
    for row, issue in enumerate(issues, 4):
        lines = 1
        for col, (key, _, width) in enumerate(_COLUMNS, 1):
            cell = sheet.cell(row, col)
            value = _text(cell, issue.get(key))
            cell.font = emphasis if key == "reason" else regular
            cell.fill = bands[row % 2]
            cell.alignment = alignment
            length = sum(max(1, len(wrap(line, width - 4))) for line in value.splitlines())
            lines = max(lines, length)
        sheet.row_dimensions[row].height = min(405, max(36, 16 * lines + 8))


def _history(sheet, history):
    sheet.freeze_panes = "B2"
    for column, (key, label, width) in enumerate((
        ("filename", "Tệp Excel", 30), ("vessel", "Tàu", 22), ("voyage", "Chuyến", 15),
        ("saved", "Lưu lúc (UTC)", 31), ("effect", "Trạng thái", 18), ("reason", "Thay đổi theo ô", 65),
        ("id", "Mã bản báo cáo", 35),
    ), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
        cell = sheet.cell(1, column)
        _text(cell, label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="29577B")
        for row, item in enumerate(history, 2):
            cell = sheet.cell(row, column)
            _text(cell, item.get(key))
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.auto_filter.ref = f"A1:G{len(history) + 1}"
    for row, item in enumerate(history, 2):
        sheet.row_dimensions[row].height = min(405, max(36, 16 * len(item["reason"].splitlines()) + 8))


def write_issues(path, issues, *, history=()):
    """Save one snapshot. Never replace the old list unless the new XLSX is complete."""
    target = Path(path)
    if target.suffix.lower() != ".xlsx":
        raise ValueError("Chọn tên tệp có đuôi .xlsx để xuất danh sách.")
    issues = list(issues)
    destination = target.resolve()
    if target.is_symlink() or any(
        item.get("path") and Path(item["path"]).resolve() == destination for item in issues
    ):
        raise ValueError("Chọn tệp mới để tránh ghi đè báo cáo TDR gốc.")
    book = Workbook()
    temporary = None
    try:
        _populate(book.active, issues)
        if history:
            _history(book.create_sheet("Lịch sử sửa"), history)
        # A non-Excel suffix also prevents Watch from importing a partial file.
        with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            book.save(stream)
        os.replace(temporary, target)
        temporary = None
    except PermissionError as exc:
        raise PermissionError("Hãy đóng tệp đang mở trong Excel hoặc chọn nơi lưu khác.") from exc
    finally:
        book.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(issues)

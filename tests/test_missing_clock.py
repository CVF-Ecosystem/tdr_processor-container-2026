"""A missing From or To leaves a calendar date in Excel's Hours cell, never a stop."""
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3

import openpyxl
from openpyxl.utils.datetime import CALENDAR_MAC_1904, to_excel
import pandas as pd
import pytest

from tests.test_corrections import data
from utils.corrections import list_issues, save_changes
from utils.excel_utils import elapsed_hours
from utils.output_store import DATABASE

START = datetime(2026, 1, 1, 8)


def hours_cell(cell, start, end):
    """Store what Excel calculates for =To-From in a cell shown as h:mm."""
    cell.value = (to_excel(end) if end else 0) - (to_excel(start) if start else 0)
    cell.number_format = "h:mm;@"


def summary(root):
    with closing(sqlite3.connect(root / DATABASE)) as conn:
        return pd.read_sql_query("SELECT * FROM vessel_summary", conn).iloc[0]


@pytest.mark.parametrize("value,hours", [
    (datetime(1773, 1, 4, 9), -1113111),
    (datetime(1900, 1, 1), 24),
    (datetime(1900, 1, 1, 3), 27),
    (datetime(2026, 12, 23, 15, 30), 1113111.5),
    (timedelta(hours=1, minutes=30), 1.5),
    (None, 0),
])
def test_elapsed_hours_keeps_sign_and_whole_days(value, hours):
    assert elapsed_hours(value) == hours


def test_elapsed_hours_on_the_1904_calendar():
    assert elapsed_hours(datetime(1904, 1, 2, 3), CALENDAR_MAC_1904) == 27


@pytest.mark.parametrize("missing,cell", [("to", "J12"), ("from", "I12")])
def test_vessel_break_without_a_clock_has_no_productivity(tmp_path, monkeypatch, missing, cell):
    path, root, processor = data(tmp_path, monkeypatch)
    # Work runs 08:00-22:00, so the bare clock part would be a plausible 4 or 11 hours.
    known = START + timedelta(hours=12 if missing == "to" else 3)
    start, end = (known, None) if missing == "to" else (None, known)
    with closing(openpyxl.load_workbook(path)) as book:
        ws = book.active
        ws["E6"], ws["E8"] = START + timedelta(hours=15), START + timedelta(hours=14)
        ws["I12"], ws["J12"] = start, end
        hours_cell(ws["K12"], start, end)
        hours_cell(ws["K15"], start, end)
        book.save(path)

    assert processor.process_tdr_files([path])["processed_count"] == 1
    row = summary(root)
    assert pd.isna(row["Net Working (hrs)"]) and pd.isna(row["Vessel Moves/Net Hour"])
    assert pd.isna(row["Break time (hrs)"]) and cell in row["Break Check"]

    issue = next(i for i in list_issues(root) if i["scope"] == "Giờ ngưng")
    assert cell in issue["location"]
    save_changes(root, issue["id"], {cell: "01/01/2026 21:00" if missing == "to" else "01/01/2026 10:00"})
    row = summary(root)
    assert row["Break time (hrs)"] == 1 and row["Net Working (hrs)"] == 13
    assert not row["Break Check"]


@pytest.mark.parametrize("missing", ["to", "from"])
def test_crane_stop_without_a_clock_has_no_hours(tmp_path, monkeypatch, missing):
    path, root, processor = data(tmp_path, monkeypatch)
    start = None if missing == "from" else START + timedelta(hours=1)
    end = None if missing == "to" else START + timedelta(hours=2)
    with closing(openpyxl.load_workbook(path)) as book:
        ws = book.active
        ws["B41"] = "CRANES PRODUCTIVITY"
        for column, label, value in zip(
            "BCDEFK",
            ("QC No.", "Start", "End", "Gross working", "Delay times", "Total (Conts)"),
            ("GW01", START, START + timedelta(hours=7), timedelta(hours=7), timedelta(), 150),
        ):
            ws[column + "42"], ws[column + "44"] = label, value
        ws["B52"], ws["B53"], ws["C53"] = "* Delay times record:", "QC No.", "GW01"
        ws["B55"], ws["C55"], ws["D55"], ws["E55"] = "Stop - 1", "From", "To", "Hours"
        ws["C56"], ws["D56"], ws["B60"] = start, end, "Total stop"
        hours_cell(ws["E56"], start, end)
        book.save(path)

    assert processor.process_tdr_files([path], confirm_review=lambda *_: True)["processed_count"] == 1
    stops = pd.read_csv(processor.data_csv_dir / "delay_details.csv")
    assert len(stops) == 1 and stops["Duration (hrs)"].isna().all()
    cranes = pd.read_csv(processor.data_csv_dir / "qc_productivity.csv")
    assert cranes["Net moves/h"].isna().all()
    review = cranes["QC Check"][0]
    assert "Thiếu hoặc sai giờ ngưng làm hàng" in review
    assert ("Giờ ngưng làm hàng âm" in review) == (missing == "to")

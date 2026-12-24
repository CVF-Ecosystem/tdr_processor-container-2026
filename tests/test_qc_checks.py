"""QC checks apply within a single vessel report, before aggregation."""
from datetime import datetime, timedelta

import openpyxl
import pytest

from data_extractors import DataExtractor
from utils.qc_times import build_qc, QC_CODES


T = datetime(2026, 2, 1, 20)


def qc(code="GC01", moves=100):
    return {"QC No.": code, "Start Time": T, "End Time": T + timedelta(hours=10), "Total Conts": moves}


def stop(code="GC01", hour=1, group=1):
    return {"QC No.": code, "From Time": T + timedelta(hours=hour),
            "To Time": T + timedelta(hours=hour + 1), "Stop Category": f"Stop - {group}",
            "Error Code": "d", "Duration (hrs)": 1}


@pytest.mark.parametrize("code", ["GG01", "GG02", "GC05", "GW06", "GCW2"])
def test_invalid_code_affects_whole_report_without_renaming(code):
    assert QC_CODES == ("GC01", "GC02", "GW01", "GW02", "GW03", "GW04", "GW05")
    rows, _ = build_qc([qc(code, 50), qc("GW01", 50)], [], info={"Grand Total Conts": 100})
    assert all(code in x["review"] and "2%" in x["review"] for x in rows)
    assert all(x["net"] is None and x["driving"] is None for x in rows)
    assert {x["crane"] for x in rows} == {code, "GW01"}
    rows, _ = build_qc([qc()], [stop(code)])
    assert code in rows[0]["review"]


def test_gs_is_separate_and_threshold_is_strict():
    assert build_qc([qc("GS")], [stop("GS")]) == ([], [])
    for count in (0, 97, 98, 100, 102, 103):
        rows, _ = build_qc([qc("GC1", count)], [], info={"Grand Total Conts": 100})
        assert bool(rows[0]["review"]) == (abs(count - 100) > 2)


def test_after_departure_flag_before_clipping():
    info = {"ATD": T + timedelta(hours=11)}
    rows, _ = build_qc([qc(), qc("GW01")], [stop(hour=12)], info=info)
    assert all("02/02/2026 08:00" in r["review"] and "ATD 02/02/2026 07:00" in r["review"] for r in rows)
    rows, _ = build_qc([qc()], [stop(hour=10.5)], info=info)
    assert rows[0]["net"] == rows[0]["driving"] == 10


@pytest.mark.parametrize(("legend", "label"), [
    ("Power cut", "Mất điện (d)"), ("Stop", "Ngưng làm hàng (d)"),
])
def test_stop_group_decides_deduction_even_if_legend_changes(legend, label):
    book = openpyxl.Workbook()
    book.active["B82"] = f" ( c ) TOS problem / ( d ) {legend} / ( e ) Accident"
    rows, stops = build_qc([qc()], [stop()], book.active)
    assert stops[0]["kind"] == label
    assert rows[0]["net"] == 10 and rows[0]["driving"] == 9
    book.close()


def test_reader_keeps_unknown_codes_and_all_rows_until_total(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    for addr, value in {"B41": "CRANES PRODUCTIVITY", "B42": "QC No.", "C42": "Start",
                        "D42": "End", "H42": "Total (Conts)", "B44": "GG01",
                        "C44": T, "D44": T + timedelta(hours=10), "H44": 100,
                        "B48": "* Delay times record:", "B49": "QC No.", "C49": "GG02"}.items():
        sheet[addr] = value
    for group, row in [(1, 51), (2, 59)]:
        sheet[f"B{row}"] = f"Stop - {group}"
        for c, text in enumerate(("From", "To", "Hours"), start=3):
            sheet.cell(row, c).value = text
        for n in range(1, 7):
            sheet.cell(row+n, 3).value = T + timedelta(hours=n)
            sheet.cell(row+n, 4).value = T + timedelta(hours=n+1)
            sheet.cell(row+n, 5).value = timedelta(hours=1)
        sheet.cell(row+7, 2).value = "Total stop"
        # Some old template totals omit the two additional lines.
        sheet.cell(row+7, 5).value = timedelta(hours=4)
    path = tmp_path / "extra.xlsx"
    book.save(path)
    reader = DataExtractor(sheet, path)
    reader.vessel_name, reader.voyage_no = "Sample", "01"
    rows = reader.extract_qc_productivity()
    events = reader.extract_delay_details(T.date())
    assert [x["QC No."] for x in rows] == ["GG01"]
    assert len(events) == 12 and {x["QC No."] for x in events} == {"GG02"}
    assert [x["Stop Category"] for x in events] == ["Stop - 1"]*6 + ["Stop - 2"]*6
    assert "GG01" in build_qc(rows, events)[0][0]["review"]
    sheet["E52"] = -1
    sheet["D52"] = None
    events = reader.extract_delay_details(T.date())
    assert events[0]["Duration (hrs)"] is None
    assert "âm" in build_qc([qc("GG02")], events)[0][0]["review"]
    book.close()


def test_empty_stop_block_still_has_to_name_a_port_crane():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["B54"] = "* Delay times record:"
    sheet["G55"] = "GC05"
    rows, _ = build_qc([qc("GW05")], [], sheet)
    assert "GC05" in rows[0]["review"] and rows[0]["net"] is None
    book.close()


@pytest.mark.parametrize("delay,first,second,ok", [
    (0, 1, 1, True), (None, 1, 1, True), (0, 0.5, 1.5, False),
    (0, 1, None, False), (0, 1, -1, False), (3, 1, 1, False),
    (1, None, None, True), (2, None, None, True),
])
def test_delay_fallback_needs_subtotals_for_same_crane_and_group(delay, first, second, ok):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["B1"] = "* Delay times record:"
    sheet["C2"], sheet["G2"] = "GW01", "GC01"
    for num, value in enumerate((first, second), 1):
        r = 3 * num
        sheet.cell(r, 2, f"Stop - {num}")
        for start in (3, 7):
            for j, name in enumerate(("From", "To", "Hours")):
                sheet.cell(r, start + j, name)
        sheet.cell(r+2, 2, "Total stop")
        sheet.cell(r+2, 5, timedelta(hours=1))
        if value is not None:
            sheet.cell(r+2, 9, timedelta(hours=value))
    row = qc()
    row["Delay times (hrs)"] = delay
    rows, _ = build_qc([row], [stop(), stop(hour=3, group=2)], sheet)
    if first == 0.5:
        assert "I5" in rows[0]["review"] and "60 phút" in rows[0]["review"]
    assert (not rows[0]["review"]) == ok
    assert rows[0]["net"] == (9 if ok else None)
    assert rows[0]["driving"] == (8 if ok else None)
    book.close()

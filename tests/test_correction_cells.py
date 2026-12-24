"""Synthetic input forms only. Exercises the correction layer and the TDR reader."""
from datetime import datetime, timedelta

import pytest
from openpyxl import Workbook

from data_extractors import DataExtractor
from data_transformers import VesselTransformer
from utils.correction_cells import apply_edits, fields
from utils.qc_times import build_qc


START = datetime(2025, 2, 6, 8)
HOUR = timedelta(hours=1)


@pytest.fixture
def ws():
    book = Workbook()
    sheet = book.active
    for addr, value in {
        "B2": "Vessel:", "E2": "SAMPLE", "B3": "Voyage:", "E3": "001",
        "L5": "ATB:", "O5": START, "L6": "Gangway secured:", "O6": START,
        "B7": "Commenced discharge:", "E7": START,
        "B8": "Completed loading:", "E8": START + 10 * HOUR,
        "B9": "ATD:", "E9": START + 12 * HOUR,
    }.items():
        sheet[addr] = value
    yield sheet
    book.close()


def reader(ws, tmp_path):
    path = tmp_path / "sample.xlsx"
    path.touch()
    return DataExtractor(ws, path)


def test_correct_milestones_and_missing_departure(ws, tmp_path):
    ws["E9"] = None
    assert {f["key"]: f["value"] for f in fields(ws)}["E9"] == ""
    apply_edits(ws, {"O5": "06/02/2025 07:30", "E9": "06/02/2025 21:00", "E3": "007"})
    result = reader(ws, tmp_path).extract_vessel_info()
    assert result["Voyage"] == "007"
    assert result["ATD"] == START + 13 * HOUR
    assert result["Gangway Secured"] == START
    assert result["Portstay (hrs)"] == 13.5


@pytest.mark.parametrize("bad", [
    {"O5": "31/02/2025 20:00"}, {"E9": "10:30"}, {"E8": ""},
    {"E2": "=1+1"}, {"E3": "@SUM(B1)"}, {"Q32": "123"}, {"B9": "fake"},
])
def test_bad_change_does_not_change_other_cells(ws, bad):
    with pytest.raises(ValueError):
        apply_edits(ws, {"O6": "06/02/2025 09:00", **bad})
    assert ws["O6"].value == START


@pytest.mark.parametrize("column", ["K", "L"])
def test_break_missing_end_and_shifted_column(ws, column, tmp_path):
    for addr, value in {
        "B10": "Break Time", "C11": "From", "D11": "To", "E11": "Hours",
        "I11": "From", "J11": "To", column + "11": "Hours",
        "C12": START, "D12": START + HOUR, "E12": HOUR,
        "I13": START + 5 * HOUR, column + "13": -90 * HOUR,
        "B17": "Total stop", "E17": HOUR, column + "17": -90 * HOUR,
    }.items():
        ws[addr] = value
    extract = reader(ws, tmp_path)
    assert extract.extract_vessel_info()["Net Working (hrs)"] is None
    editable = {f["cell"] for f in fields(ws)}
    assert {"C12", "D12", "I13", "J13"} <= editable
    assert "E17" not in editable and column + "17" not in editable
    with pytest.raises(ValueError):
        apply_edits(ws, {"J13": "06/02/2025 12:00"})
    apply_edits(ws, {"J13": "06/02/2025 14:30"})
    assert ws[column + "17"].value == 1.5 * HOUR and ws["E17"].value == HOUR
    result = VesselTransformer.calculate_kpis(extract.extract_vessel_info())
    assert result["Net Working (hrs)"] == 7.5
    assert not result["Break Check"]
    apply_edits(ws, {"J13": "", "I13": ""})
    assert ws[column + "17"].value == timedelta()


def make_qc(ws):
    for addr, value in {
        "B40": "CRANES PRODUCTIVITY", "B41": "QC No.", "C41": "Start",
        "D41": "End", "E41": "Gross working", "F41": "Delay times",
        "G41": "Net working", "H42": "Dis.", "I42": "Load", "J42": "Shift",
        "K41": "Total (Conts)", "B43": "GG01", "C43": START, "D43": START + 9 * HOUR,
        "E43": 9 * HOUR, "F43": HOUR, "G43": 8 * HOUR, "H43": 5, "I43": 4, "K43": 9,
        "B50": "* Delay times record:", "B51": "QC No.", "C51": "GG01", "G51": "GC05",
        "B53": "Stop - 2", "C53": "From", "D53": "To", "E53": "Hours",
        "G53": "From", "H53": "To", "I53": "Hours",
        "C59": START + 24 * HOUR, "D59": START + 25 * HOUR, "E59": HOUR,
        "B60": "Total stop", "E60": HOUR,
    }.items():
        ws[addr] = value
    ws._tdr_formulas = {"F43": "=$E$60", "C51": "=B43"}


def test_qc_edits_pull_simple_links_and_reparse(ws, tmp_path):
    make_qc(ws)
    editable = {f["cell"] for f in fields(ws)}
    assert {"B43", "G51", "D43", "H43", "I43", "J43", "C59", "D59"} <= editable
    assert not ({"C51", "E43", "F43", "G43", "K43", "E59", "E60"} & editable)
    apply_edits(ws, {"B43": "GC01", "G51": "GW01", "I43": "6", "D43": "06/02/2025 18:00",
                     "C59": "06/02/2025 13:00", "D59": "06/02/2025 15:00"})
    assert ws["C51"].value == "GC01" and ws["G51"].value == "GW01"
    assert ws["E43"].value == 10 * HOUR
    assert ws["E59"].value == ws["E60"].value == ws["F43"].value == 2 * HOUR
    assert ws["K43"].value == 11
    extract = reader(ws, tmp_path)
    info = extract.extract_vessel_info()
    rows, _ = build_qc(extract.extract_qc_productivity(),
                       extract.extract_delay_details(extract.reference_date_for_events), ws, info)
    assert len(rows) == 1 and not rows[0]["review"]
    assert rows[0]["net"] == rows[0]["driving"] == 8


@pytest.mark.parametrize("bad", [{"B43": "GX01"}, {"I43": "-1"}, {"I43": "1.2"}, {"F43": "3"}])
def test_qc_edit_is_restricted(ws, bad):
    make_qc(ws)
    with pytest.raises(ValueError):
        apply_edits(ws, bad)
    assert ws["B43"].value == "GG01"


def test_unsupported_reference_is_not_evaluated_or_replaced(ws):
    make_qc(ws)
    ws._tdr_formulas["F43"] = "=SUM(E60,E80)"
    with pytest.raises(ValueError, match="F43"):
        apply_edits(ws, {"C59": "06/02/2025 13:00", "D59": "06/02/2025 15:00"})
    assert ws["F43"].value == HOUR
    assert ws["C59"].value == START + 24 * HOUR


def test_milestone_reference_updates_qc_and_gross(ws):
    make_qc(ws)
    ws["D43"] = ws["E8"].value
    ws._tdr_formulas["D43"] = "=$E$8"
    apply_edits(ws, {"E8": "06/02/2025 17:00"})
    assert ws["D43"].value == START + 9 * HOUR
    assert ws["E43"].value == 9 * HOUR


def test_grand_total_is_editable_only_when_not_formula(ws, tmp_path):
    ws["B20"] = "Grand Total"
    ws["N20"] = 0
    ws._tdr_formulas = {}
    assert "N20" in {f["cell"] for f in fields(ws)}
    apply_edits(ws, {"N20": "100"})
    assert reader(ws, tmp_path).extract_vessel_info()["Grand Total Conts"] == 100
    ws._tdr_formulas["N20"] = "=SUM(N18:N19)"
    assert "N20" not in {f["cell"] for f in fields(ws)}
    with pytest.raises(ValueError):
        apply_edits(ws, {"N20": "101"})


def test_time_only_stop_requires_explicit_dates_atomically(ws):
    from datetime import time
    short_breaks(ws)
    ws["I12"] = time(11)
    ws["I13"], ws["J13"], ws["K13"] = time(15), time(16), HOUR
    with pytest.raises(ValueError, match="ngày và giờ.*I12.*J12"):
        apply_edits(ws, {"J12": "06/02/2025 13:00"})
    with pytest.raises(ValueError, match="I13.*J13"):
        apply_edits(ws, {"I12": "06/02/2025 11:00", "J12": "06/02/2025 13:00"})
    assert ws["J12"].value is None
    apply_edits(ws, {"I12": "06/02/2025 11:00", "J12": "06/02/2025 13:00",
                     "I13": "06/02/2025 15:00", "J13": "06/02/2025 16:00"})
    assert ws["K15"].value == 3 * HOUR


def test_crane_heading_link_through_intermediate_display(ws):
    make_qc(ws)
    ws["C70"] = "GG01"
    ws._tdr_formulas.update(C51="=C70", C70="=B43")
    assert "C51" not in {f["cell"] for f in fields(ws)}
    apply_edits(ws, {"B43": "GW02"})
    assert ws["C51"].value == "GW02"


def short_breaks(ws):
    for addr, value in {
        "B10": "Break Time", "C11": "From", "D11": "To", "E11": "Hours",
        "I11": "From", "J11": "To", "K11": "Hours", "I12": START + HOUR,
        "B15": "Total stop", "K15": -HOUR,
    }.items():
        ws[addr] = value


@pytest.mark.parametrize("hours", [3 * HOUR, 3 / 24, datetime(1900, 1, 1, 3).time()])
def test_correcting_another_stop_preserves_hours_only(ws, tmp_path, hours):
    short_breaks(ws)
    ws["K13"] = hours
    apply_edits(ws, {"J12": "06/02/2025 11:00"})
    assert ws["K13"].value == hours and ws["K15"].value == 5 * HOUR
    info = reader(ws, tmp_path).extract_vessel_info()
    assert info["Net Working (hrs)"] == 5 and info["Break Check"]


def test_negative_duration_only_is_not_erased(ws):
    short_breaks(ws)
    ws["K13"] = -HOUR
    with pytest.raises(ValueError, match="K13"):
        apply_edits(ws, {"J12": "06/02/2025 11:00"})
    assert ws["J12"].value is None and ws["K15"].value == -HOUR


@pytest.mark.parametrize("bad", ["07/02/2025 10:00", "06/03/2025 10:00", "06/02/2026 10:00"])
def test_reject_stop_outside_call_but_allow_overnight(ws, bad):
    short_breaks(ws)
    with pytest.raises(ValueError, match="J12.*ATB.*ATD"):
        apply_edits(ws, {"J12": bad})
    assert ws["J12"].value is None
    apply_edits(ws, {"E9": "07/02/2025 02:00", "J12": "07/02/2025 01:00"})
    assert ws["K15"].value == 16 * HOUR
    with pytest.raises(ValueError, match="J12"):
        apply_edits(ws, {"E9": "06/02/2025 19:00"})


@pytest.mark.parametrize("start,end", [
    ("06/02/2025 07:00", "06/02/2025 09:00"),
    ("06/02/2025 19:00", "07/02/2025 01:00"),
    ("07/02/2025 01:00", "07/02/2025 02:00"),
])
def test_reject_stop_outside_call_for_cranes(ws, start, end):
    make_qc(ws)
    with pytest.raises(ValueError, match="[CD]59.*ATB.*ATD"):
        apply_edits(ws, {"C59": start, "D59": end})
    assert ws["C59"].value == START + 24 * HOUR

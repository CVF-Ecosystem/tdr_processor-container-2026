"""Vessel-level break reconciliation using synthetic in-memory TDR forms."""
from datetime import datetime, timedelta

import pytest
from openpyxl import Workbook

import config
from data_extractors import DataExtractor
from data_transformers import VesselTransformer


@pytest.fixture
def vessel(tmp_path):
    path = tmp_path / "sample.xlsx"
    path.touch()
    ws = Workbook().active
    first = datetime(2024, 8, 11, 5)
    ws["L1"], ws["O1"] = "ATB:", first - timedelta(hours=1)
    ws["B2"], ws["E2"] = "ATD:", first + timedelta(hours=13)
    ws["B3"], ws["E3"] = "Commenced discharge:", first
    ws["B4"], ws["E4"] = "Completed loading:", first + timedelta(hours=12)
    ws["B5"] = config.LABEL_GRAND_TOTAL_IN_CONTAINER_SUMMARY
    ws[f"{config.CONTAINER_SUMMARY_ROW_TOTAL_CONTS_COL_LETTER}5"] = 120
    ws["B10"] = "Break Time"
    ws["C11"], ws["D11"] = "From", "To"
    ws["I11"], ws["J11"] = "From", "To"
    def read(dis=(), load=(), reported=None, shifted=False, remark_gap=False, clock_only=False):
        total_row = max(15, 12 + len(dis), 12 + len(load))
        ws[f"B{total_row}"] = "Total stop"
        ws[f"B{total_row + 1}"] = "Stop legend (m) Waiting for cargo"
        for entries, col in [(dis, 3), (load, 9)]:
            hours_col = col + (3 if col == 9 and shifted else 2)
            ws.cell(11, hours_col, "Hours")
            total = timedelta()
            for row, (start, end, reason) in enumerate(entries, 12):
                ws.cell(row, col, first + timedelta(hours=start))
                if end is not None:
                    ws.cell(row, col + 1, first + timedelta(hours=end))
                    total += timedelta(hours=end - start)
                note_col = hours_col + 1 + int(remark_gap)
                ws.cell(11, note_col, "Remark")
                ws.cell(row, note_col, reason)
                if clock_only and col == 9:
                    for i in (col, col + 1):
                        ws.cell(row, i).value = ws.cell(row, i).value.time()
            ws.cell(total_row, hours_col, total)
        if reported is not None:
            ws.cell(total_row, hours_col).value = timedelta(hours=reported)
        info = DataExtractor(ws, path).extract_vessel_info()
        return VesselTransformer.calculate_kpis(info)

    return read


def test_stop_before_work_does_not_inflate_productivity(vessel):
    result = vessel([(-1, 0, "Vessel request")], [(1, 3, "(m)"), (7, 9, "m")])
    assert result["Break Check"] == ""
    assert result["Break Dis (hrs)"] == 1
    assert result["Break Load (hrs)"] == 4
    assert result["Break Time (hrs)"] == result["Break time (hrs)"] == 4
    assert result["Wait Reason"] == "Chờ hàng"
    assert result["Wait (hrs)"] == 4
    assert result["Net Working (hrs)"] == 8
    assert result["Vessel Moves/Net Hour"] == 15


def test_repair_recorded_twice_is_one_absence_in_one_visit(vessel):
    absence = [(2, 8, "Đi sửa chữa")]
    result = vessel(absence, absence)
    assert result["Break Check"] == ""
    assert result["Portstay (hrs)"] == 14
    assert result["Gross Working (hrs)"] == 12
    assert result["Net Working (hrs)"] == 6
    assert result["Vessel Moves/Net Hour"] == 20
    assert result["Wait (hrs)"] == 6
    assert result["Wait Reason"] == "Đi sửa chữa"


def test_clip_partial_overlaps_and_read_only_actual_reasons(vessel):
    result = vessel([(-1, 2, "Other"), (10, 13, "Other")], [(1, 4, "Chờ kế hoạch xuất")])
    assert result["Break Time (hrs)"] == 6
    assert result["Wait Reason"] == "Chờ kế hoạch xuất"
    assert result["Wait (hrs)"] == 3
    assert result["Net Working (hrs)"] == 6


@pytest.mark.parametrize("load", [[(1, 4, "m")], [(1, None, "m")], [(3, 2, "m")], []])
def test_inconsistent_hours_keep_form_total_with_warning(vessel, load):
    result = vessel(load=load, reported=2)
    assert result["Break Check"]
    assert result["Break Time (hrs)"] == 2
    assert result["Net Working (hrs)"] == 10
    assert result["Wait (hrs)"] == 0


def test_zero_stops_with_legend_is_not_a_wait(vessel):
    result = vessel()
    assert result["Break Check"] == ""
    assert result["Wait Reason"] == ""
    assert result["Wait (hrs)"] == 0
    assert result["Net Working (hrs)"] == 12



def test_crane_repair_is_not_a_vessel_absence(vessel):
    result = vessel(load=[(5, 6, "Sửa chữa cẩu")])
    assert result["Wait Reason"] == ""
    assert result["Wait (hrs)"] == 0
    assert result["Net Working (hrs)"] == 11


def test_outside_work_is_removed_only_when_stop_totals_reconcile(vessel):
    result = vessel(load=[(-1, 1, "(m)")], reported=3)
    assert result["Break Check"]
    assert result["Break Time (hrs)"] == 3
    assert result["Net Working (hrs)"] == 9

def test_extra_rows_and_shifted_hours_follow_table_headers(vessel):
    result = vessel(load=[(1, 2, "m"), (3, 4, "m"), (5, 6, "m"), (7, 8, "m")], shifted=True)
    assert result["Break Check"] == ""
    assert result["Break Load (hrs)"] == 4
    assert result["Wait Reason"] == "Chờ hàng"
    assert result["Net Working (hrs)"] == 8


def test_inconsistent_other_stop_does_not_hide_supported_wait(vessel):
    result = vessel(load=[(1, 6, "Chờ kế hoạch xuất"), (8, 9, "m")], reported=5)
    assert result["Break Check"]
    assert result["Wait Reason"] == "Chờ kế hoạch xuất"
    assert result["Wait (hrs)"] == 5
    assert result["Net Working (hrs)"] == 7


def test_port_call_is_not_classified_as_repair_without_confirmation(vessel):
    result = vessel(load=[(1, 6, "Tàu ra làm hàng và quay về xuất tiếp")])
    assert result["Break Check"] == ""
    assert result["Wait Reason"] == "Rời cầu rồi quay lại"
    assert result["Wait (hrs)"] == 5


@pytest.mark.parametrize("hours", [-40, -0.25, 13, 12])
def test_bad_break_total_leaves_ship_and_gross_but_no_net_kpi(vessel, hours):
    result = vessel(load=[(1, None, "m")], reported=hours)
    assert result["Break Check"]
    assert result["Break time (hrs)"] is None
    assert result["Net Working (hrs)"] is None
    assert result["Vessel Moves/Net Hour"] is None
    assert result["Vessel Moves/Gross Hour"] == 10


def test_reconciled_duplicate_can_exceed_gross_before_union(vessel):
    absence = [(1, 9, "m")]
    result = vessel(absence, absence)
    assert result["Net Working (hrs)"] == 4
    assert result["Vessel Moves/Net Hour"] == 30


def test_break_remark_after_spacer_stays_on_its_side(vessel):
    result = vessel(dis=[(1, 3, "")], load=[(4, 8, "Chờ kế hoạch xuất")], remark_gap=True)
    assert result["Wait Reason"] == "Chờ kế hoạch xuất"
    assert result["Wait (hrs)"] == 4


def test_date_free_clock_does_not_force_pre_work_deduction(vessel):
    result = vessel(dis=[(-1, 0, "")], load=[(1, 1.5, "m")], clock_only=True)
    assert result["Break Check"] == ""
    assert result["Net Working (hrs)"] == 11.5
    assert result["Break Time (hrs)"] == result["Wait (hrs)"] == 0.5


@pytest.mark.parametrize("hours,warning", [(6, False), (30, True), (1, True)])
def test_clock_across_midnight_must_fit_once(hours, warning):
    from datetime import time
    from utils.vessel_breaks import reconcile_breaks

    start = datetime(2024, 1, 1, 22)
    info = {"Break Dis (hrs)": 1, "Break Load (hrs)": 0, "Gross Working (hrs)": hours}
    reconcile_breaks(info, start, start + timedelta(hours=hours), [(time(23, 30), time(0, 30), "m")])
    assert bool(info["Break Check"]) == warning
    assert info["Wait (hrs)"] == (0 if warning else 1)

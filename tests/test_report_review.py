from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import openpyxl
import pandas as pd
import pytest

from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils.report_review import date_checks, review_reasons

T = datetime(2026, 1, 10, 8)


def test_holiday_inside_work_and_strict_thresholds():
    d = {"ATB": T, "ETB": T - timedelta(days=30), "ATD": T + timedelta(days=30),
         "Commenced Discharge": T + timedelta(days=7), "Completed Discharge": T + timedelta(days=8),
         "Commenced Loading": T + timedelta(days=22), "Completed Loading": T + timedelta(days=23)}
    assert date_checks(d) == []
    for k, delta in (("ETB", -1), ("ATB", -1), ("ATD", 1)):
        assert k in date_checks({**d, k:d[k] + timedelta(seconds=delta)})[0]
    assert "Gangway" in date_checks({**d, "Gangway Secured": T - timedelta(hours=1)})[0]
    assert date_checks({**d, "Completed Discharge": T})[0].endswith("bị đảo thứ tự.")


def test_marker_only_as_word_and_unreported_containers():
    for name in ("A (DEMO)", "new TEST", "TEST-1", "tàu_Demo"):
        assert review_reasons({}, [], name)
    for name in ("CONTEST", "DEMON", "TEST1", "Tàu thật"):
        assert not review_reasons({}, [], name)
    for info in ({}, {"Grand Total Conts":0}):
        assert "622" in review_reasons(info, [{"Total Conts":620},{"Total Conts":2}], "A")[0]


def save_sample(file):
    workbook(file)
    wb = openpyxl.load_workbook(file)
    wb.active["E2"] = "ALPHA (DEMO)"
    wb.save(file)
    wb.close()


@pytest.mark.parametrize("workers", [1, 2])
def test_hold_then_explicit_review_and_renamed_copy(tmp_path, monkeypatch, workers):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "a.xlsx"
    save_sample(path)
    p = ReportProcessor(output_dir=tmp_path / "out")
    result = p.process_tdr_files([path], max_workers=workers)
    assert result["processed_count"] == 0
    assert result["skipped_details"][0]["needs_review"]
    assert "DEMO" in result["skipped_details"][0]["reason"]
    assert not (p.data_csv_dir / "vessel_summary.csv").exists()
    prompt = Mock(return_value=True)
    result = p.process_tdr_files([path], max_workers=workers, confirm_review=prompt)
    assert result["processed_count"] == 1
    assert prompt.call_count == 1
    assert "DEMO" in pd.read_csv(p.data_csv_dir / "vessel_summary.csv")["Review Confirmed"][0]
    other = tmp_path / "b.xlsx"
    other.write_bytes(path.read_bytes())
    result = p.process_tdr_files([other], confirm_review=prompt)
    assert prompt.call_count == 1 and not result["processed_count"]
    assert result["skipped_details"][0]["duplicate_of"] == path.name


def test_modified_file_needs_new_review(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "a.xlsx"
    save_sample(path)
    def review(path, _message):
        path.write_bytes(b"changed")
        return True
    result = ReportProcessor(output_dir=tmp_path / "out").process_tdr_files([path], confirm_review=review)
    assert not result["processed_count"] and result["skipped_details"][0]["retryable"]


def test_desktop_defaults_to_hold_and_requires_explicit_matching_confirmation(tmp_path, monkeypatch):
    import main
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "a.xlsx"
    save_sample(path)
    processor = ReportProcessor(output_dir=tmp_path / "out")
    held = processor.process_tdr_files([path])
    assert not held["processed_count"]
    view = SimpleNamespace(ask=Mock(), _after_import=None)
    app = SimpleNamespace(view=view, start_processing=Mock(), open_review=Mock())
    main.App._ask_dates(app, held["date_questions"])
    app.start_processing.assert_not_called()
    options = view.ask.call_args.args[1]
    options[0][1]()
    app.start_processing.assert_not_called()
    options[1][1]()
    approval = app.start_processing.call_args.kwargs["approval"]
    assert approval == (path, main.output_store.digest(path))
    assert not processor.process_tdr_files([path], approval=(path, "stale"))["processed_count"]
    assert processor.process_tdr_files([path], approval=approval)["processed_count"] == 1


def test_desktop_asks_whether_a_file_corrects_its_call_or_is_another(tmp_path):
    import main
    path = tmp_path / "a.xlsx"
    view = SimpleNamespace(ask=Mock(), _after_import=None)
    app = SimpleNamespace(view=view, start_processing=Mock(), open_review=Mock())
    app._ask_dates = lambda pending: main.App._ask_dates(app, pending)
    app._ask_dates([(path, "sha", "Hỏi", [("Sửa lại 01S", "id1"), ("Là chuyến khác", "add")]), (path, "next", "Ngày")])
    labels, actions = zip(*[(label, run) for label, run, _ in view.ask.call_args.args[1]])
    assert labels == ("Sửa lại 01S", "Là chuyến khác", "Để sau")
    actions[0]()
    assert app.start_processing.call_args.kwargs["approval"] == (path, "sha", "id1")
    actions[1]()
    assert app.start_processing.call_args.kwargs["approval"] == (path, "sha", "add")
    assert app._date_queue == [(path, "next", "Ngày")]
    actions[2]()
    assert "Ngày" in view.ask.call_args.args[0]


def test_old_report_still_visible_with_date_warning():
    from dashboard_api import _build_vessels
    row = {"Vessel Name":"A", "Voyage":"01", "Filename":"a.xlsx", "ATB":T,
           "ATD":T+timedelta(hours=12), "ETB":T-timedelta(days=365),
           "Portstay (hrs)":12, "Wait Reason":"Chờ hàng", "Wait (hrs)":2}
    original = _build_vessels(pd.DataFrame([row]),pd.DataFrame())[0]
    assert original["dateChecks"] and original["portstay"] == 12 and original["waitHours"] == 2
    row["Review Confirmed"] = "ETB"
    assert not _build_vessels(pd.DataFrame([row]),pd.DataFrame())[0]["dateChecks"]


def test_qc_net_uses_stop_groups_for_port_and_crane():
    from utils.qc_times import build_qc
    row = {"QC No.": "GC1", "Total Conts": 200, "Start Time": T, "End Time": T+timedelta(hours=10)}
    def stop(start, end, group, code=""):
        return {"QC No.":"GC01", "From Time": T+timedelta(hours=start),
                "To Time":T+timedelta(hours=end), "Error Code":code, "Stop Category":f"Stop - {group}"}
    result, _ = build_qc([row], [stop(-1, 1, 2, "m"), stop(0, 1, 2), stop(1, 2, 3, "w"), stop(3, 4, 1, "d")])
    x=result[0]
    assert x["gross"] == 10 and x["excluded"] == 2 and x["net"] == 8
    assert x["conts"]/x["net"] == 25 and x["driving"] == 7 and x["allStopped"] == 3
    for code in "abcdefgh":
        x = build_qc([row], [stop(0, 1, 1, code)])[0][0]
        assert x["net"] == 10 and x["driving"] == 9
    for bad in ([stop(0, 1, 4)], [stop(0, 10, 1)], [stop(0, 2, 1),stop(1, 3, 2)]):
        result, _ = build_qc([row], bad)
        assert result[0]["review"] and result[0]["net"] is None


def test_empty_qc_slots_do_not_end_crane_table(tmp_path):
    from data_extractors import DataExtractor
    book = openpyxl.Workbook()
    ws = book.active
    ws["B41"] = "CRANES PRODUCTIVITY"
    for key, value in {"B42": "QC No.", "C42": "Start", "D42": "End", "H42": "Total (Conts)"}.items():
        ws[key] = value
    for r in (45, 50, 54):
        ws[f"B{r}"] = "GC" + str(r)
        ws[f"C{r}"], ws[f"D{r}"] = T, T+timedelta(hours=4)
        ws[f"H{r}"] = 100
    ws["B51"] = "OPEN/CLOSE HATCH"
    book.save(tmp_path / "qc.xlsx")
    reader = DataExtractor(ws, tmp_path / "qc.xlsx")
    reader.vessel_name, reader.voyage_no = "Sample", "A1"
    assert [x["QC No."] for x in reader.extract_qc_productivity()] == ["GC45","GC50"]
    book.close()


def test_stop_blocks_follow_headers_and_preserve_days(tmp_path):
    from data_extractors import DataExtractor
    book = openpyxl.Workbook()
    ws = book.active
    ws["B40"] = "* Delay times record:"
    ws["B41"] = "QC No."
    ws["B43"] = "Stop - 1"
    for col in (3, 7, 12, 16):
        ws.cell(41,col).value = "GC"+str(col)
        for i, title in enumerate(("From", "To", "Hours")):
            ws.cell(43,col+i).value = title
        ws.cell(46,col).value = T
        ws.cell(46,col+1).value = T+timedelta(hours=364)
        ws.cell(46,col+2).value = datetime(1900,1,15,4)
    ws["B48"] = "Total stop"
    book.save(tmp_path / "qc.xlsx")
    reader = DataExtractor(ws, tmp_path / "qc.xlsx")
    reader.vessel_name, reader.voyage_no = "Sample", "A1"
    events = reader.extract_delay_details(T.date())
    assert [(d["QC No."], d["Duration (hrs)"]) for d in events] == [
        ("GC3",364),("GC7",364),("GC12",364),("GC16",364)]
    book.close()

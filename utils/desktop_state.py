"""Desktop read model. No Tk, scheduler or file access. Published on the UI thread."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Optional


class Phase(str, Enum):
    READY = "ready"
    IMPORTING = "importing"
    IMPORTED = "imported"
    UNCHANGED = "unchanged"
    REVIEW = "review"
    WAIT_EXCEL = "wait_excel"
    MISSING_FOLDER = "missing_folder"
    MISSING_STORE = "missing_store"
    ERROR = "error"


@dataclass(frozen=True)
class Report:
    filename: str
    vessel: str = ""
    voyage: str = ""
    reason: str = ""
    report_id: str = ""
    needs_check: bool = False  # Imported, with figures of its own to compare.


@dataclass(frozen=True)
class DesktopState:
    phase: Phase = Phase.READY
    message: str = "Sẵn sàng."
    source: str = ""
    processed: int = 0
    unchanged: int = 0
    replaced: int = 0  # Calls whose earlier figures this import replaced.
    review_total: Optional[int] = None
    reports: tuple[Report, ...] = ()
    issues: tuple[Report, ...] = ()
    progress: int = 0
    watching: bool = False
    folder_missing: bool = False
    mail_notice: str = ""
    retrying: bool = False
    formula_notice: str = ""
    dashboard_notice: str = ""
    settings_notice: str = ""
    review_notice: str = ""  # Published, but the review list could not be updated.

    def begin(self, source):
        return DesktopState(Phase.IMPORTING, "Đang nhập báo cáo…", source,
                            watching=self.watching, folder_missing=self.folder_missing,
                            review_total=self.review_total, formula_notice=self.formula_notice,
                            dashboard_notice=self.dashboard_notice)

    def finish(self, result, *, retrying=False):
        issues = []
        unchanged = 0
        for item in result.get("skipped_details", ()):
            if item.get("duplicate_of") or item.get("reason") == "Đã được xử lý trước đó":
                unchanged += 1
            else:
                issues.append(Report(Path(item.get("filename") or "?").name,
                                     item.get("vessel", ""), item.get("voyage", ""),
                                     item.get("reason") or "Kiểm tra lại tệp."))
        reports = tuple(Report(Path(r["filename"]).name, r.get("vessel", ""), r.get("voyage", ""),
                               report_id=r.get("report_id", ""), needs_check=bool(r.get("needs_check")))
                        for r in result.get("reports", ()))
        doubtful = any(r.needs_check for r in reports)
        count = result.get("processed_count", 0)
        total = result.get("review_count", self.review_total)
        notice = result.get("review_error") or ""
        if result.get("export_failed") or result.get("fatal"):
            count, reports = 0, ()
            if result.get("retryable_export"):
                phase = Phase.WAIT_EXCEL
                text = "Chưa lưu được kết quả. Đóng Excel. " + (
                    "Ứng dụng sẽ thử lại." if retrying else "Sau đó nhập lại báo cáo.")
            else:
                phase, text = Phase.ERROR, result.get("message") or "Chưa lưu được kết quả."
        elif issues or doubtful or notice:
            phase = Phase.REVIEW
            text = " ".join(filter(None, (
                f"Đã nhập {count} tệp.",
                f"Lần này có {len(issues)} tệp chưa nhập." if issues
                else "Có số liệu cần đối chiếu." if doubtful else "",
                notice or "Mở Cần kiểm tra.")))
        elif result.get("errors"):
            phase, text = Phase.ERROR, "Có lỗi khi nhập. Kiểm tra lại kết quả."
        elif count:
            phase, text = Phase.IMPORTED, f"Đã nhập {count} tệp."
        else:
            phase, text = Phase.UNCHANGED, "Không có báo cáo mới."
        return replace(self, phase=phase, message=text, processed=count, unchanged=unchanged,
                       replaced=result.get("replaced_count", 0) if count else 0,
                       review_total=total, reports=reports, issues=tuple(issues),
                       progress=100 if count else 0, retrying=retrying, review_notice=notice)

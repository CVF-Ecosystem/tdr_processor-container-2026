from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import logging
import sqlite3
import threading
from pathlib import Path
import pandas as pd
import openpyxl  # For InvalidFileException and load_workbook
from datetime import (
    datetime,
)  # For type hints (removed 'time' to avoid naming conflict)
import time as time_module  # Use 'time_module' to avoid naming conflict with datetime.time
from typing import Dict, List, Optional, Any

from utils import saved_edits
from utils.report_review import review_reasons
from utils.output_store import OutputBusyError, check_history, digest, output_lock, stage_outputs
from utils.report_versions import (
    Versions, backfill, formula_notice, history_warnings, outdated_count, saved_at, voyage,
)
from utils.source_history import earlier_net, matches_legacy, read_legacy_rows

try:
    import config
    from data_extractors import DataExtractor
    from utils.excel_handler import append_df_to_excel
    from utils.file_utils import backup_file
    from utils.qc_times import build_qc, crane_key
    from utils.dashboard_detail import make_detail
    from data_transformers import VesselTransformer
except ImportError as e:
    logging.error(f"Import error in report_processor.py: {e}")
    raise


def include_rejections(result, rejected):
    """Account for files rejected before the processor saw them."""
    if rejected:
        result["skipped_count"] = result.get("skipped_count", 0) + len(rejected)
        result["skipped_details"] = rejected + result.get("skipped_details", [])

    result.setdefault("errors", []).extend(
        f"{item['filename']}: {item['reason']}"
        for item in result.get("skipped_details", [])
        if item["reason"] != "Đã được xử lý trước đó" and not item.get("duplicate_of")
    )
    return result


class ReportProcessor:
    def __init__(
        self, input_dir: Optional[Path] = None, output_dir: Optional[Path] = None
    ) -> None:
        # Convert strings to Path if needed
        if isinstance(input_dir, str):
            input_dir = Path(input_dir)
        if isinstance(output_dir, str):
            output_dir = Path(output_dir)

        self.input_dir: Path = input_dir if input_dir else Path("data_input")
        self.output_dir: Path = (output_dir or Path("outputs")).resolve()
        self.data_excel_dir: Path = self.output_dir / "data_excel"
        self.data_csv_dir: Path = self.output_dir / "data_csv"

        self.skipped_files_log: List[str] = []
        self.all_vessel_dfs: List[pd.DataFrame] = []
        self.all_qc_dfs: List[pd.DataFrame] = []
        self.all_qc_operator_dfs: List[pd.DataFrame] = []
        self.all_delay_dfs: List[pd.DataFrame] = []
        self.all_container_long_dfs: List[pd.DataFrame] = []
        self.processed_files_count: int = 0
        self.skipped_files_count: int = 0
        self.last_processing_error: Optional[str] = None
        self.retryable_input = False
        self.source_hashes: dict[str, str] = {}
        self.review_issues = []
        self.review_identity = ("", "")
        self.versions = None
        self.backfilled = {}

        # Thread safety: prevent concurrent processing runs from corrupting shared state
        self._processing_lock: threading.Lock = threading.Lock()

        self.data_excel_dir.mkdir(parents=True, exist_ok=True)
        self.data_csv_dir.mkdir(parents=True, exist_ok=True)

    def _process_single_file(self, filepath: Path, *, workbook=None) -> bool:
        logging.info(
            f"=== Processing file: {filepath.name} (called from ReportProcessor) ==="
        )
        self.last_processing_error = None
        self.review_identity = ("", "")
        wb = None
        try:
            # Use the workbook content, including OOXML saved with an .xls suffix.
            if workbook is not None:
                wb = workbook
            elif filepath.suffix.lower() == ".xls":
                with filepath.open("rb") as stream:
                    if stream.read(4) != bytes.fromhex("504b0304"):
                        self.last_processing_error = (
                            "Tệp Excel kiểu cũ (.xls). Mở bằng Excel, chọn Lưu thành (Save As) "
                            "kiểu .xlsx rồi nhập lại."
                        )
                        return False
                    stream.seek(0)
                    wb = openpyxl.load_workbook(stream, data_only=True)
            else:
                wb = openpyxl.load_workbook(filepath, data_only=True)
            ws = wb.active
            extractor = DataExtractor(ws, filepath)

            # --- BƯỚC 1: TRÍCH XUẤT TẤT CẢ DỮ LIỆU THÔ ---
            vessel_info: Dict[str, Any] = extractor.extract_vessel_info()
            self.review_identity = tuple(str(vessel_info.get(k) or "") for k in ("Vessel Name", "Voyage"))
            is_valid, validation_warnings = VesselTransformer.validate_vessel_info(
                vessel_info
            )
            for warning in validation_warnings:
                logging.warning(f"[{filepath.name}] {warning}")
            if not is_valid:
                self.last_processing_error = (
                    "Dữ liệu TDR không hợp lệ: " + "; ".join(validation_warnings)
                )
                logging.error(
                    f"DATA_VALIDATION_ERROR [{filepath.name}]: "
                    f"{self.last_processing_error}"
                )
                wb.close()
                return False

            initial_qc_list: List[Dict[str, Any]] = extractor.extract_qc_productivity()
            self.review_issues = review_reasons(
                vessel_info, initial_qc_list, getattr(extractor, "source_vessel_name", vessel_info.get("Vessel Name"))
            )
            delay_list_detailed: List[Dict[str, Any]] = extractor.extract_delay_details(
                extractor.reference_date_for_events
            )
            container_list_long: List[Dict[str, Any]] = (
                extractor.extract_container_details()
            )

            # --- BƯỚC 2: TÍNH TOÁN CHO VESSEL SUMMARY ---
            vessel_info = VesselTransformer.calculate_kpis(vessel_info)
            vessel_info[config.FORMULA_VERSION_COL] = config.FORMULA_VERSION

            self.all_vessel_dfs.append(pd.DataFrame([vessel_info]))

            # --- BƯỚC 3: TẠO CÁC DATAFRAME CHI TIẾT ---
            df_qc = pd.DataFrame(initial_qc_list)

            rows, stops = build_qc(initial_qc_list, delay_list_detailed, ws, vessel_info)
            self.all_vessel_dfs[-1].attrs["web_detail"] = make_detail(extractor, rows, stops, delay_list_detailed)
            if not df_qc.empty:
                # Port excludes Stop 2 and 3. Crane operation excludes all three.
                # Preserve the original workbook's Delay times for reconciliation.
                by_crane = {x["crane"]: x for x in rows}
                metrics = [by_crane[crane_key(q["QC No."])] for q in initial_qc_list]
                # Compare the same complete voyages for both Net rates.
                incomplete = any(x["review"] for x in rows)
                unmatched = any(d["crane"] not in by_crane for d in stops)
                caution = ("Có giờ ngưng chưa ghép được với cẩu." if unmatched else
                           "Cẩu khác trong chuyến cần đối chiếu." if incomplete else "")
                df_qc["QC Check"] = [x["review"] or caution for x in metrics]
                df_qc["Gross working (hrs)"] = [
                    q.get("Gross working (hrs)") if x["review"] else x["gross"]
                    for q, x in zip(initial_qc_list, metrics)
                ]
                df_qc["Excluded (hrs)"] = [x["excluded"] for x in metrics]
                df_qc["Net working (hrs)"] = [x["net"] for x in metrics]
                df_qc["Net moves/h"] = [
                    round(x["conts"] / x["net"], 1) if x["net"] else None for x in metrics
                ]
                secondary = df_qc.copy()
                secondary["ATB"] = vessel_info.get("ATB")
                secondary["ATD"] = vessel_info.get("ATD")
                secondary["Total Stop Time (hrs)"] = [x["allStopped"] for x in metrics]
                secondary["Net working (hrs)"] = [x["driving"] for x in metrics]
                secondary["Net moves/h"] = [
                    round(x["conts"] / x["driving"], 1) if x["driving"] else None for x in metrics
                ]
                # Excel serializes recurring hour fractions differently from
                # SQLite. Round only at publication, keeping sub-second accuracy.
                for frame in (df_qc, secondary):
                    for column in ("Gross working (hrs)", "Net working (hrs)",
                                   "Excluded (hrs)", "Total Stop Time (hrs)"):
                        if column in frame:
                            frame[column] = pd.to_numeric(frame[column]).round(10)
                self.all_qc_dfs.append(df_qc)
                self.all_qc_operator_dfs.append(secondary)

            self.all_delay_dfs.append(pd.DataFrame(delay_list_detailed))
            self.all_container_long_dfs.append(pd.DataFrame(container_list_long))

            logging.info(
                f"=== Finished processing: {filepath.name} (called from ReportProcessor) ==="
            )
            wb.close()
            return True

        except Exception as e:
            self.retryable_input = isinstance(e, PermissionError)
            self.last_processing_error = f"Lỗi xử lý file: {e}"
            if wb is not None:
                wb.close()
            logging.error(
                f"PROCESSOR_ERROR: Error processing {filepath.name}: {e}", exc_info=True
            )
            return False

    def _save_skipped_log(self):
        if not self.skipped_files_log:
            return

        log_path = self.output_dir / "skipped_files_log.xlsx"
        df_skipped = pd.DataFrame(self.skipped_files_log)

        try:
            df_skipped.to_excel(log_path, index=False, sheet_name="Skipped Files Log")
            logging.info(f"Đã ghi log các file bị bỏ qua vào: {log_path}")
        except Exception as e:
            logging.error(f"Không thể ghi file log các file bị bỏ qua: {e}")

    def _process_container_data(self, df_container_long_raw: pd.DataFrame):
        if df_container_long_raw.empty:
            return pd.DataFrame(), pd.DataFrame()

        # Lọc dữ liệu
        temp_df_c = df_container_long_raw.copy()
        condition_total_ops = temp_df_c["OperationType"].isin(
            [config.OP_TOTAL_DIS, config.OP_TOTAL_LOAD]
        )
        temp_df_c = temp_df_c[~condition_total_ops]
        condition_dis_load_all_ports = temp_df_c["OperationType"].isin(
            [config.OP_DISCHARGE, config.OP_LOADING]
        ) & (temp_df_c["Port"] == config.PORT_ALL)
        temp_df_c = temp_df_c[~condition_dis_load_all_ports]
        condition_shifting_all_ports = temp_df_c["OperationType"].isin(
            [config.OP_SHIFTING_DIS, config.OP_SHIFTING_LOAD]
        ) & (temp_df_c["Port"] == config.PORT_ALL)
        temp_df_c = temp_df_c[~condition_shifting_all_ports]
        df_container_long_filtered = temp_df_c.reset_index(drop=True)

        # Pivot sang wide format
        df_container_wide = pd.DataFrame()
        if not df_container_long_filtered.empty:
            try:
                df_container_long_filtered["ContainerTypeSize"] = (
                    df_container_long_filtered["ContainerCategory"]
                    + "_"
                    + df_container_long_filtered["ContainerSize"].astype(str)
                )
                df_container_pivot = pd.pivot_table(
                    df_container_long_filtered,
                    values="Quantity",
                    index=config.CONTAINER_WIDE_BASE_COLS,
                    columns="ContainerTypeSize",
                    aggfunc="sum",
                    fill_value=0,
                )
                df_container_wide = df_container_pivot.reset_index()
                quantity_cols_in_wide = [
                    col
                    for col in df_container_wide.columns
                    if col not in config.CONTAINER_WIDE_BASE_COLS
                ]
                if quantity_cols_in_wide:
                    df_container_wide[config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX[0]] = (
                        df_container_wide[quantity_cols_in_wide].sum(axis=1)
                    )
                    df_container_wide[config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX[1]] = 0
                    for col_name in quantity_cols_in_wide:
                        if "_20" in col_name:
                            df_container_wide[
                                config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX[1]
                            ] += df_container_wide[col_name] * 1
                        elif "_40" in col_name:
                            df_container_wide[
                                config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX[1]
                            ] += df_container_wide[col_name] * 2
                        elif "_45" in col_name:
                            df_container_wide[
                                config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX[1]
                            ] += df_container_wide[col_name] * 2

                ordered_value_cols = []
                for cat_cfg in config.CONTAINER_CATEGORIES_IN_ORDER:
                    for size_cfg in config.CONTAINER_SIZES_IN_ORDER:
                        col_name = f"{cat_cfg}_{size_cfg}"
                        if col_name in df_container_wide.columns:
                            ordered_value_cols.append(col_name)

                remaining_value_cols_in_wide = [
                    col
                    for col in quantity_cols_in_wide
                    if col not in ordered_value_cols
                ]
                final_container_wide_col_order = (
                    config.CONTAINER_WIDE_BASE_COLS
                    + ordered_value_cols
                    + remaining_value_cols_in_wide
                    + config.CONTAINER_WIDE_TOTAL_COLS_SUFFIX
                )
                final_container_wide_col_order = [
                    col
                    for col in final_container_wide_col_order
                    if col in df_container_wide.columns
                ]
                df_container_wide = df_container_wide[final_container_wide_col_order]

                df_container_wide["OpSortOrder"] = (
                    df_container_wide["OperationType"]
                    .map(config.OPERATION_TYPE_SORT_ORDER)
                    .fillna(999)
                )
                df_container_wide = df_container_wide.sort_values(
                    by=["Filename", "Vessel Name", "Voyage", "OpSortOrder", "Port"],
                    ascending=[True, True, True, True, True],
                )
                df_container_wide = df_container_wide.drop(columns=["OpSortOrder"])
            except Exception as e_pivot:
                logging.error(
                    f"Lỗi pivot/sắp xếp container details: {e_pivot}", exc_info=True
                )
                raise

        return df_container_long_filtered, df_container_wide

    def _prepare_df_for_sqlite(self, df: pd.DataFrame) -> pd.DataFrame:
        """Chuẩn hóa các cột datetime/Timestamp/date/time thành string trước khi ghi vào SQLite."""
        from datetime import datetime, date, time as datetime_time
        import pandas as pd

        df = df.copy()
        for col in df.columns:
            # Check if the column is datetime64 type
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                df[col] = df[col].dt.strftime('%Y-%m-%d %H:%M:%S').where(df[col].notna(), None)
            else:
                # Check if any element in the column is a datetime, date, time, or Timestamp
                try:
                    has_dt = df[col].apply(lambda x: isinstance(x, (datetime, date, pd.Timestamp, datetime_time))).any()
                except Exception:
                    has_dt = False

                if has_dt:
                    df[col] = df[col].apply(
                        lambda x: None if pd.isna(x)
                        else x.strftime('%Y-%m-%d %H:%M:%S') if isinstance(x, datetime)
                        else x.strftime('%H:%M:%S') if isinstance(x, datetime_time)
                        else x.strftime('%Y-%m-%d') if isinstance(x, date)
                        else x
                    )
        return df

    def _save_sqlite(self, final_dataframes: dict) -> None:
        """Ghi tất cả master DataFrames vào SQLite (thay thế toàn bộ — dữ liệu đã được merge đầy đủ)."""
        db_path = self.output_dir / "tdr_master.db"
        table_map = {
            "vessel_summary": config.VESSEL_MASTER_FILE,
            "qc_productivity": config.QC_MASTER_FILE,
            "qc_operator_productivity": config.QC_OPERATOR_MASTER_FILE,
            "delay_events": config.DELAY_MASTER_FILE,
            "delay_details": config.DELAY_MASTER_FILE,
            "container_details_long": config.CONTAINER_MASTER_LONG_FILE,
            "container_details_wide": config.CONTAINER_MASTER_WIDE_FILE,
        }
        con = None
        try:
            con = sqlite3.connect(db_path)
            # Publish one self-contained SQLite file, even for legacy WAL-mode input.
            con.execute("PRAGMA journal_mode=DELETE")
            con.execute("CREATE TABLE IF NOT EXISTS _tdr_sources (filename TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
            if self.versions:
                self.versions.snapshot(con)
                for alias, stamp in self.backfilled.items():
                    if alias not in self.versions.removed:
                        backfill(con, alias, self.source_hashes[alias], stamp)
            for table_name, excel_key in table_map.items():
                if (
                    excel_key in final_dataframes
                    and final_dataframes[excel_key] is not None
                ):
                    df = final_dataframes[excel_key]
                    if len(df.columns):
                        # Chuẩn hóa datetime/Timestamp thành string cho SQLite (tương thích Python 3.12+)
                        df_sqlite = self._prepare_df_for_sqlite(df)
                        df_sqlite.to_sql(table_name, con, if_exists="replace", index=False)
                        logging.info(
                            f"[SQLite] Đã ghi bảng '{table_name}' — {len(df_sqlite)} rows."
                        )
            with con:
                con.executemany("INSERT OR REPLACE INTO _tdr_sources VALUES (?, ?)", self.source_hashes.items())
            logging.info(f"[SQLite] Database đã được lưu tại: {db_path}")
        except Exception as e:
            logging.error(f"[SQLite] Lỗi khi ghi database: {e}", exc_info=True)
            raise
        finally:
            if con is not None:
                con.close()

    def _save_csv_files(self, final_dataframes: dict):
        logging.info("Bắt đầu chuyển đổi tất cả master data sang CSV...")
        csv_map = {
            "vessel_summary.csv": config.VESSEL_MASTER_FILE,
            "qc_productivity.csv": config.QC_MASTER_FILE,
            "delay_details.csv": config.DELAY_MASTER_FILE,
            "container_details_wide.csv": config.CONTAINER_MASTER_WIDE_FILE,
            "container_details_long.csv": config.CONTAINER_MASTER_LONG_FILE,
            # <<< THÊM FILE MỚI VÀO MAP
            "qc_operator_productivity.csv": config.QC_OPERATOR_MASTER_FILE,
        }

        for csv_name, excel_name in csv_map.items():
            if (
                excel_name in final_dataframes
                and final_dataframes[excel_name] is not None
            ):
                df_to_write_csv = final_dataframes[excel_name]
                csv_path = self.data_csv_dir / csv_name
                df_to_write_csv.to_csv(csv_path, index=False, encoding="utf-8-sig")
                logging.info(
                    f"Đã xuất file CSV: {csv_name} với {len(df_to_write_csv)} dòng."
                )
            else:
                logging.info(
                    f"Bỏ qua xuất file CSV '{csv_name}' vì không có dữ liệu tương ứng."
                )

    def _report_frames(self):
        """Use the same projection for publishing and for checking old reports."""
        # --- Bước 1: Concat tất cả dữ liệu mới ---
        df_vessel_new = (
            pd.concat(self.all_vessel_dfs, ignore_index=True)
            if self.all_vessel_dfs
            else pd.DataFrame()
        )
        df_qc_new = (
            pd.concat(self.all_qc_dfs, ignore_index=True)
            if self.all_qc_dfs
            else pd.DataFrame()
        )
        df_qc_operator_new = (
            pd.concat(self.all_qc_operator_dfs, ignore_index=True)
            if self.all_qc_operator_dfs
            else pd.DataFrame()
        )
        df_delay_new = (
            pd.concat(self.all_delay_dfs, ignore_index=True)
            if self.all_delay_dfs
            else pd.DataFrame()
        )
        df_container_long_new = (
            pd.concat(self.all_container_long_dfs, ignore_index=True)
            if self.all_container_long_dfs
            else pd.DataFrame()
        )

        # --- Bước 2: Đổi tên và lọc cột cho từng DataFrame ---
        # Safely select columns - only include columns that actually exist in the DataFrame
        def safe_select_columns(df, col_renames, col_order):
            """Safely rename and select columns from DataFrame"""
            if df.empty:
                return df

            # Apply column renames (if any exist)
            if col_renames:
                df = df.rename(columns=col_renames)

            # Filter to only include columns that exist in the DataFrame
            existing_cols = [col for col in col_order if col in df.columns]
            if not existing_cols:
                logging.warning(
                    f"No columns from order list found in DataFrame. Columns available: {df.columns.tolist()}"
                )
                return df

            return df[existing_cols]

        final_df_vessel = safe_select_columns(
            df_vessel_new,
            config.VESSEL_COL_RENAMES_OUTPUT,
            config.VESSEL_COLS_OUTPUT_ORDER,
        )
        final_df_qc = safe_select_columns(
            df_qc_new, config.QC_COL_RENAMES_OUTPUT, config.QC_COLS_OUTPUT_ORDER
        )

        # <<< THAY ĐỔI TÊN CỘT VÀ THỨ TỰ CỘT CHO QC OPERATOR >>>
        # Bỏ cột "Delay times (hrs)" cũ và thêm cột "Total Stop Time (hrs)" mới
        QC_OPERATOR_COLS_OUTPUT_ORDER_NEW = [
            "Filename",
            "Vessel Name",
            "Voyage",
            "ATB",
            "ATD",
            "QC No.",
            "Start Time",
            "End Time",
            "Gross working (hrs)",
            "Total Stop Time (hrs)",
            "Net working (hrs)",
            "Discharge Conts",
            "Load Conts",
            "Shifting Conts",
            "Total Conts",
            "Gross moves/h",
            "Net moves/h",
            "QC Check",
        ]
        # Đổi tên cột "Delay times (hrs)" thành "Total Stop Time (hrs)"
        df_qc_operator_new = df_qc_operator_new.drop(
            columns=["Delay times (hrs)"], errors="ignore"
        )
        final_df_qc_operator = safe_select_columns(
            df_qc_operator_new,
            config.QC_OPERATOR_COL_RENAMES_OUTPUT,
            QC_OPERATOR_COLS_OUTPUT_ORDER_NEW,
        )
        # <<< KẾT THÚC THAY ĐỔI >>>

        final_df_delay = safe_select_columns(
            df_delay_new, {}, config.DELAY_DETAILS_COLS_OUTPUT_ORDER
        )
        final_df_container_long, final_df_container_wide = self._process_container_data(
            df_container_long_new
        )

        # --- Bước 3: Ghi file Excel ---
        return {
            config.VESSEL_MASTER_FILE: (
                final_df_vessel,
                config.VESSEL_SUMMARY_SHEET,
                {
                    "datetime_cols_to_format": config.VESSEL_DATETIME_COLS_FORMAT,
                    "index": False,
                },
            ),
            config.QC_MASTER_FILE: (
                final_df_qc,
                config.QC_PRODUCTIVITY_SHEET,
                {"time_cols_to_format": config.QC_TIME_COLS_FORMAT, "index": False},
            ),
            config.QC_OPERATOR_MASTER_FILE: (
                final_df_qc_operator,
                config.QC_OPERATOR_PRODUCTIVITY_SHEET,
                {"index": False},
            ),
            config.DELAY_MASTER_FILE: (
                final_df_delay,
                config.DELAY_DETAILS_SHEET,
                {
                    "datetime_cols_to_format": config.DELAY_DATETIME_COLS_FORMAT,
                    "index": False,
                },
            ),
            config.CONTAINER_MASTER_WIDE_FILE: (
                final_df_container_wide,
                config.CONTAINER_SUMMARY_WIDE_SHEET,
                {"index": False},
            ),
            config.CONTAINER_MASTER_LONG_FILE: (
                final_df_container_long,
                config.CONTAINER_SUMMARY_LONG_SHEET,
                {"index": False},
            ),
        }

    def _aggregate_and_save_data(self) -> str:
        if (
            not self.all_vessel_dfs
            and not self.all_qc_dfs
            and not self.all_delay_dfs
            and not self.all_container_long_dfs
        ):
            if self.source_hashes or (self.versions and self.versions.archive):
                # Only verified metadata and inactive revisions are new. Do not regenerate historical rows.
                with stage_outputs(self.output_dir) as work:
                    staged = ReportProcessor(output_dir=work)
                    staged.source_hashes = self.source_hashes
                    staged.versions = self.versions
                    staged.backfilled = self.backfilled
                    staged._save_sqlite({})
            self._save_skipped_log()
            if self.skipped_files_count > 0 and self.processed_files_count == 0:
                has_validation_error = any(
                    entry.get("reason", "").startswith("Dữ liệu TDR không hợp lệ")
                    for entry in self.skipped_files_log
                )
                if has_validation_error:
                    return (
                        "Không có dữ liệu hợp lệ để xử lý. "
                        "Vui lòng kiểm tra skipped_files_log.xlsx."
                    )
                if any(item["reason"] != "Đã được xử lý trước đó" for item in self.skipped_files_log):
                    return "Chưa thêm hồ sơ nào. Kiểm tra lý do bỏ qua trước khi thử lại."
                return "Tất cả file đã chọn đều đã được xử lý trước đó."
            return "Không có dữ liệu mới hợp lệ nào được trích xuất."

        output_map_excel = self._report_frames()
        self._publish_reports(output_map_excel)
        self._save_skipped_log()
        msg = f"Xử lý hoàn tất!\nĐã cập nhật dữ liệu vào thư mục:\n{self.data_excel_dir}"
        if self.skipped_files_count > 0:
            msg += f"\nĐã bỏ qua {self.skipped_files_count} file (xem chi tiết trong skipped_files_log.xlsx)."
        return msg

    def _publish_reports(self, output_map_excel):
        final_df_vessel = output_map_excel[config.VESSEL_MASTER_FILE][0]
        replacing = set(final_df_vessel["Filename"])
        if self.versions:
            replacing.update(self.versions.removed)

        # Build every output on the same volume, preserving the live reports on failure.
        with stage_outputs(self.output_dir) as work:
            staged = ReportProcessor(output_dir=work)
            staged.source_hashes = self.source_hashes
            staged.versions = self.versions
            staged.backfilled = self.backfilled
            final_dataframes_for_csv = {}
            def stamp(frame):
                if self.versions:
                    self.versions.stamp_summary(frame, final_dataframes_for_csv.get(config.QC_MASTER_FILE, pd.DataFrame()))
            for filename in sorted(output_map_excel, key=lambda k: k == config.VESSEL_MASTER_FILE):
                df, sheet_name, kwargs = output_map_excel[filename]
                file_path = staged.data_excel_dir / filename
                if df is not None and (not df.empty or file_path.exists()):
                    backup_file(self.data_excel_dir / filename)
                    final_df = append_df_to_excel(
                        file_path, df, sheet_name, strict=True,
                        prepare_report=stamp if filename == config.VESSEL_MASTER_FILE else None,
                        replace_filenames=replacing, **kwargs,
                    )
                    if final_df is None:
                        raise OSError(f"Could not save Excel report: {filename}")
                    final_dataframes_for_csv[filename] = final_df
            staged._save_csv_files(final_dataframes_for_csv)
            staged._save_sqlite(final_dataframes_for_csv)
        saved_edits.keep(self.output_dir)

    def revision_choices(self):
        """Read-only proposals for pre-existing duplicates. Never choose on upgrade."""
        _, hashes = check_history(self.output_dir)
        return Versions(self.output_dir, hashes).choices()

    def resolve_revisions(self, selections):
        """One explicit confirmation for a list of (group fingerprint, winning alias)."""
        with output_lock(self.output_dir):
            _, hashes = check_history(self.output_dir)
            staged = ReportProcessor(output_dir=self.output_dir)
            versions = staged.versions = Versions(self.output_dir, hashes)
            choices = {g["group"]: g for g in versions.choices()}
            for token, winner in selections.items():
                group = choices.get(token)
                if not group or winner not in group["aliases"]:
                    raise ValueError("Danh sách báo cáo đã thay đổi. Cần đối chiếu lại.")
                for alias in group["aliases"]:
                    if alias != winner:
                        versions.removed[alias] = versions.live[alias]
                        versions.messages.append(f"Đã thay {alias} bằng {winner}.")
            if versions.removed:
                mapping = {book: (pd.DataFrame(columns=["Filename"]), sheet, opts)
                           for book, (_, sheet, opts) in staged._report_frames().items()}
                staged._publish_reports(mapping)
            return versions.messages

    def restore_report(self, report_id, *, previous_of=None):
        """Explicit restore, never invoked by an ordinary import or by Watch."""
        with output_lock(self.output_dir):
            _, hashes = check_history(self.output_dir)
            staged = ReportProcessor(output_dir=self.output_dir)
            staged.versions = Versions(self.output_dir, hashes)
            if previous_of:
                report_id = staged.versions.edit_parents.get(previous_of)
                if not report_id:
                    raise ValueError("Lần sửa này chưa có bản hợp lệ trước đó để lấy lại.")
            frames = staged.versions.restore(report_id, previous_of=previous_of)
            for ver in staged.versions.added.values():
                if ver.sha256:
                    staged.source_hashes[ver.alias] = ver.sha256
            mapping = {book: (frames.get(book, pd.DataFrame()), sheet, opts)
                       for book, (_, sheet, opts) in staged._report_frames().items()}
            staged._publish_reports(mapping)
            return staged.versions.messages

    def _groups(self):
        return (self.all_vessel_dfs, self.all_qc_dfs, self.all_qc_operator_dfs,
                self.all_delay_dfs, self.all_container_long_dfs)

    def _parse_isolated(self, path):
        worker = ReportProcessor(input_dir=self.input_dir, output_dir=self.output_dir)
        try:
            fingerprint = digest(path)
        except OSError as exc:
            worker.last_processing_error = str(exc)
            worker.retryable_input = isinstance(exc, PermissionError)
            return worker, False, None
        return worker, worker._process_single_file(path), fingerprint

    def process_tdr_files(
        self,
        input_file_paths: list[Path],
        update_status_callback=None,
        update_progress_callback=None,
        overwrite: bool = False,
        *, max_workers: int = 1, confirm_review=None, rejected_inputs=None, approval=None,
    ) -> dict:
        # Acquire lock to prevent concurrent processing runs from corrupting shared state
        if not self._processing_lock.acquire(blocking=False):
            logging.warning(
                "ReportProcessor: Processing already in progress. Skipping concurrent request."
            )
            return {
                "message": "Processing already in progress. Please wait.",
                "export_failed": True,
                "retryable_export": True,
                "time_taken": 0.0,
                "processed_count": 0,
                "skipped_count": len(input_file_paths),
            }
        try:
            with output_lock(self.output_dir):
                existing, hashes = check_history(self.output_dir)
                with (ThreadPoolExecutor(max_workers) if max_workers > 1 else nullcontext()) as pool:
                    return self._process_tdr_files_internal(
                        input_file_paths, update_status_callback, update_progress_callback,
                        overwrite, existing, hashes, pool, confirm_review, rejected_inputs, approval,
                    )
        except Exception as exc:
            if not isinstance(exc, (OutputBusyError, PermissionError)):
                logging.error("Không thể cập nhật bộ báo cáo: %s", exc)
            return {
                "export_failed": True,
                "retryable_export": isinstance(exc, (OutputBusyError, PermissionError)),
                "message": str(exc),
                "errors": [str(exc)],
                "processed_count": 0,
                "skipped_count": len(input_file_paths),
                "skipped_details": [],
                "time_taken": 0.0,
            }
        finally:
            self._processing_lock.release()

    def _process_tdr_files_internal(
        self,
        input_file_paths: list[Path],
        update_status_callback=None,
        update_progress_callback=None,
        overwrite: bool = False,
        existing_filenames=None,
        hashes=None,
        pool=None,
        confirm_review=None,
        rejected_inputs=None, approval=None,
    ) -> dict:
        from utils.corrections import _workbook, ignored_sources, needs_check, remember_import

        start_total_time = time_module.perf_counter()
        self.all_vessel_dfs.clear()
        self.all_qc_dfs.clear()
        self.all_qc_operator_dfs.clear()  # Bug fix: was missing in refactored method
        self.all_delay_dfs.clear()
        self.all_container_long_dfs.clear()
        self.processed_files_count = 0
        self.skipped_files_count = 0
        self.skipped_files_log.clear()

        self.source_hashes.clear()
        existing_filenames = existing_filenames or set()
        hashes = hashes or {}

        total_files = len(input_file_paths)

        if update_progress_callback:
            update_progress_callback(0, total_files)

        scanned = {}
        rejected = {}
        identities = {}
        date_questions = []

        def skip(path, reason, **details):
            if not details.get("duplicate_of") and not reason.startswith((
                "Không đổi.", "Đã được xử lý", "Bản đã lưu trong lịch sử", "Bản cũ hơn",
            )):
                rejected[path] = reason
            self.skipped_files_count += 1
            self.skipped_files_log.append({
                "filename": path.name, "reason": reason,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                **details,
            })

        def unchanged(path, fingerprint):
            try:
                return digest(path) == fingerprint
            except OSError:
                return False

        # Resolve verified originals before renamed copies. The source name alone
        # never authorizes deleting an earlier voyage.
        unread_edits = saved_edits.keep(self.output_dir)
        versions = self.versions = Versions(self.output_dir, hashes)
        self.backfilled = {}
        legacy = existing_filenames - hashes.keys()
        verify = {p.name for p in input_file_paths if p.name in legacy}
        history = read_legacy_rows(self.output_dir, verify, versions.outdated) if verify else {}
        known = {value: name for name, value in sorted(hashes.items())}
        ignored = ignored_sources(self.output_dir)
        retired = {v.sha256: v for v in versions.retired.values() if v.sha256}
        ordered = sorted(input_file_paths, key=lambda p: (p.name not in legacy, p.name not in existing_filenames))
        incoming = []
        published = {}
        seen = {}
        tasks = {}
        if pool:
            for idx, path in enumerate(ordered):
                if overwrite or path.name not in existing_filenames:
                    tasks[idx] = pool.submit(self._parse_isolated, path)

        def accept(report, worker):
            detail = worker.all_vessel_dfs[0]
            report.web_detail = detail.attrs.get("web_detail")
            published[report.alias] = dict(
                report_id=report.report_id, filename=report.alias,
                vessel=str(detail.iloc[0].get("Vessel Name") or ""),
                voyage=str(detail.iloc[0].get("Voyage") or ""),
            )
            for dest, group in zip(self._groups(), worker._groups()):
                for frame in group:
                    if not frame.empty:
                        frame["Filename"] = report.alias
                    dest.append(frame)
            if report.sha256:
                self.source_hashes[report.alias] = report.sha256
            self.processed_files_count += 1

        def register(alias, fingerprint, modified):
            """Bind a verified source. Another file of that name is then a revision."""
            current = versions.live[alias]
            current.sha256 = self.source_hashes[alias] = fingerprint
            current.modified = self.backfilled[alias] = modified
            known[fingerprint] = alias
            legacy.discard(alias)

        for idx, path in enumerate(ordered):
            if idx and update_progress_callback:
                update_progress_callback(idx, total_files)
            name = path.name
            if update_status_callback:
                update_status_callback(f"Kiểm tra file: {name}")
            parsed = tasks[idx].result() if idx in tasks else None
            try:
                fingerprint = parsed[2] if parsed else (digest(path) if path.is_file() else None)
            except OSError as exc:
                skip(path, str(exc), retryable=isinstance(exc, PermissionError))
                continue
            scanned[path] = fingerprint
            previous = known.get(fingerprint)
            current = versions.live.get(previous)
            trail = versions.trail(current.report_id) if current else []
            refresh = previous in versions.outdated and name not in legacy
            if not previous and fingerprint in ignored:
                skip(path, "Đã được xử lý: đã chọn giữ báo cáo đang dùng.")
                continue
            restored = None
            if trail and not refresh:
                # Watch and a forced replay of the unedited source must not
                # silently discard a correction committed in the application.
                skip(path, "Không đổi. Đã giữ bản sửa trong ứng dụng.", duplicate_of=previous)
                continue
            same = current and current.source_name == name
            # Same content, old calculation: recompute in place under the
            # existing alias and report id. Never promote an archived revision.
            if (fingerprint in seen or (previous and not refresh and not (overwrite and same))
                    or (not previous and fingerprint in retired)):
                if not unchanged(path, fingerprint):
                    skip(path, "Tệp thay đổi trong lúc đọc. Hãy thử lại.", retryable=True)
                elif fingerprint in seen:
                    other = seen[fingerprint]
                    skip(path, f"Không đổi. Trùng nội dung với {other}. Chỉ kiểm tra một lần.", duplicate_of=other)
                elif same:
                    if not versions.live[previous].modified:
                        stamp = saved_at(path)
                        if stamp and unchanged(path, fingerprint):
                            self.source_hashes[previous] = fingerprint
                            self.backfilled[previous] = versions.live[previous].modified = stamp
                    skip(path, "Đã được xử lý trước đó")
                elif previous:
                    skip(path, f"Không đổi. Trùng nội dung với {previous}. Chỉ tính một lần.", duplicate_of=previous)
                else:
                    skip(path, f"Bản đã lưu trong lịch sử của {retired[fingerprint].source_name}. Muốn lấy lại, dùng chức năng phục hồi riêng.")
                continue

            if not previous and name not in legacy:
                # The results were deleted since. The cells typed in the application come back.
                trail = restored = versions.waiting.get(fingerprint)
            if update_status_callback:
                update_status_callback(f"Processing...: {name} ({idx+1}/{total_files})")
            if trail:
                worker = ReportProcessor(input_dir=self.input_dir, output_dir=self.output_dir)
                try:
                    with _workbook(path, fingerprint, trail) as book:
                        success = worker._process_single_file(path, workbook=book)
                except (ValueError, OSError) as exc:
                    worker.last_processing_error = str(exc)
                    worker.retryable_input = isinstance(exc, PermissionError)
                    success = False
            elif parsed:
                worker, success, fingerprint = parsed
            else:
                # Keep the single-file parser on this instance for local hooks.
                worker = ReportProcessor(input_dir=self.input_dir, output_dir=self.output_dir)
                sizes = [len(group) for group in self._groups()]
                self.retryable_input = False
                self.last_processing_error = None
                self.review_issues = []
                success = self._process_single_file(path)
                worker.review_issues = self.review_issues
                worker.review_identity = self.review_identity
                worker.retryable_input = self.retryable_input
                worker.last_processing_error = self.last_processing_error
                for src, dest, size in zip(self._groups(), worker._groups(), sizes):
                    dest.extend(src[size:])
                    del src[size:]
            identities[path] = worker.review_identity
            # The same bytes the user was asked about, so a date question is settled as well.
            approved = bool(fingerprint and approval and tuple(approval[:2]) == (path, fingerprint))
            modified = saved_at(path) if success else None
            if success and fingerprint and not unchanged(path, fingerprint):
                skip(path, "Tệp thay đổi trong lúc đọc. Hãy thử lại.", retryable=True)
                continue
            verified = False
            if name in legacy:
                current = versions.live[name]
                outdated = name in versions.outdated
                net = earlier_net(worker.all_vessel_dfs[0].iloc[0]) if success and outdated else None
                if success and matches_legacy(
                        name, worker._report_frames(), history, versions.outdated, net):
                    # A verified report under an old formula is recalculated on a
                    # plain import, exactly like one that already has a fingerprint.
                    if not overwrite and not outdated:
                        register(name, fingerprint, modified)
                        skip(path, "Đã được xử lý trước đó")
                        continue
                    previous = name
                    same = verified = True
            if not success or not worker.all_vessel_dfs:
                reason = worker.last_processing_error or "Lỗi trong quá trình xử lý (xem tdr_processor.log)"
                if name in existing_filenames:
                    reason = "Nội dung đã thay đổi. " + reason
                skip(path, reason, retryable=worker.retryable_input)
                continue
            if worker.review_issues:
                reason = " ".join(worker.review_issues)
                confirmed = Versions.confirmation(current, worker.review_issues) if trail else ""
                if not confirmed and not approved and (
                        not fingerprint or not confirm_review or not confirm_review(path, reason)):
                    if fingerprint:
                        date_questions.append((path, fingerprint, reason))
                    if fingerprint:
                        seen[fingerprint] = name
                    skip(path, ("Đang giữ số cũ. " if name in legacy else "Chưa tính vào số liệu. ") + reason +
                         " Sửa Excel rồi nhập lại hoặc chọn tệp trong ứng dụng để xác nhận.",
                         needs_review=True)
                    continue
                if not unchanged(path, fingerprint):
                    skip(path, "Tệp đã đổi sau khi kiểm tra. Hãy nhập lại.", retryable=True)
                    continue
                worker.all_vessel_dfs[0]["Review Confirmed"] = reason
            if verified:
                # Only now, so a report still waiting for confirmation stays listed.
                register(name, fingerprint, modified)
            trip = voyage(worker.all_vessel_dfs[0].iloc[0])
            if fingerprint:
                seen[fingerprint] = name
            replaces = None
            if not (same or refresh):
                owners = versions.other_calls(name, trip[:2])
                choice = approval[2] if approved and len(approval) > 2 else None
                replaces = next((v for v in owners if v.report_id == choice), None)
                if owners and any(v.trip[:2] == trip[:2] for v in versions.live.values()):
                    skip(path, f"Tên tệp này đang dùng cho chuyến {owners[0].call}, còn chuyến ghi trong Excel đã có ở "
                         "tệp khác. Cần đối chiếu.", needs_review=True)
                    continue
                if owners and not replaces and choice != "add":
                    question = (f"Tên tệp này đang dùng cho {', '.join(v.call for v in owners)}. "
                                f"Excel vừa nhập ghi {' · '.join(worker.review_identity)}.")
                    if any(versions.trail(v.report_id) for v in owners):
                        question += " Chuyến cũ có ô đã sửa trong ứng dụng, thay thì các ô đó không còn dùng."
                    if fingerprint:
                        # Too many calls under one name to offer each. Then it is a reused name.
                        date_questions.append((path, fingerprint, question, [
                            *((f"Sửa lại {v.number}", v.report_id) for v in (owners if len(owners) < 3 else ())),
                            ("Là chuyến khác", "add")]))
                    skip(path, question + " Chưa nhập. Nhập lại trong ứng dụng để chọn sửa chuyến cũ hay là chuyến khác.",
                         needs_review=True)
                    continue
            if same or refresh:
                current = versions.live[previous]
                if current.trip != trip:
                    skip(path, "Bộ đọc xác định chuyến khác trước. Cần đối chiếu.")
                    continue
                current.modified = modified
                versions.added[previous] = current
                accept(current, worker)
            else:
                version = versions.new(name, fingerprint, modified, trip)
                version.restored = restored
                version.replaces = replaces
                incoming.append((version, path, worker))

        for report, worker in versions.choose(incoming, skip):
            # A newer revision in this batch supersedes a same-byte reprocess.
            for alias in [k for k, v in versions.removed.items() if v.trip == report.trip and k in self.source_hashes]:
                self.source_hashes.pop(alias)
                published.pop(alias, None)
                for group in self._groups():
                    group[:] = [f for f in group if f.empty or f.iloc[0]["Filename"] != alias]
                if alias != report.alias:
                    versions.added.pop(alias, None)
            accept(report, worker)
        if update_progress_callback and total_files:
            update_progress_callback(total_files, total_files)

        try:
            result_message = self._aggregate_and_save_data()
            if versions.messages:
                result_message += "\n" + "\n".join(versions.messages)
            remaining = None
            try:
                remaining = outdated_count(self.output_dir)
                if remaining:
                    result_message += "\n" + formula_notice(remaining)
                coverage = history_warnings(self.output_dir)
            except (sqlite3.Error, OSError):
                coverage = [{"filename": "", "reason": "Chưa xác minh đủ chi tiết."}]
            if coverage:
                result_message += "\nTổng tạm tính. Cần đối chiếu " + ", ".join(dict.fromkeys(c["filename"] for c in coverage))
            previous_ids = {v.report_id for v in versions.live.values()}
            published_ids = [v.report_id for v in versions.added.values()]
            to_check, review_error = remember_import(
                self.output_dir, scanned, {**(rejected_inputs or {}), **rejected}, identities,
                reports=published_ids, new_reports=[uid for uid in published_ids if uid not in previous_ids],
                skipped=self.skipped_files_count + len(rejected_inputs or {}),
            )
            review_count = None if to_check is None else len({i["id"] for i in to_check})
            # The store keeps older calls to compare. Say here which reports of this import are among them.
            doubtful = {c.get("report_id") for c in coverage}
            for report in published.values():
                report["needs_check"] = report["report_id"] in doubtful or needs_check(report, to_check or ())
            if None in doubtful:
                review_error = review_error or "Chưa đọc được cảnh báo của kho. Hãy nhập lại để đối chiếu."
            review_error = " ".join(filter(None, (unread_edits, review_error)))
            if review_error:
                result_message += "\n" + review_error
            elif review_count:
                result_message += f"\nCó {review_count} tệp cần kiểm tra. Mở Cần kiểm tra để xem và sửa."
            end_total_time = time_module.perf_counter()
            time_taken = end_total_time - start_total_time

            logging.info(
                f"Tổng thời gian xử lý {self.processed_files_count} file mới: {time_taken:.2f} giây"
            )

            return {
                "message": result_message,
                "review_count": review_count,
                "review_error": review_error,
                "replacements": versions.messages,
                "replaced_count": len(versions.removed),
                "data_warnings": coverage,
                "outdated_count": remaining,
                "time_taken": time_taken,
                "processed_count": self.processed_files_count,
                "reports": list(published.values()),
                "date_questions": date_questions,
                "skipped_count": self.skipped_files_count,
                "skipped_details": self.skipped_files_log.copy(),
            }

        except Exception as e_agg:
            end_total_time = time_module.perf_counter()
            time_taken = end_total_time - start_total_time
            if not isinstance(e_agg, (OutputBusyError, PermissionError)):
                logging.exception("Lỗi khi tổng hợp hoặc lưu dữ liệu: %s", e_agg)
            logging.info(f"Tổng thời gian xử lý (kể cả lỗi): {time_taken:.2f} giây")
            return {
                "export_failed": True,
                "retryable_export": isinstance(e_agg, (OutputBusyError, PermissionError)),
                "errors": [f"Export failed: {e_agg}"],
                "message": (str(e_agg) if isinstance(e_agg, OutputBusyError)
                            else f"Lỗi khi tổng hợp/lưu dữ liệu: {e_agg}"),
                "time_taken": time_taken,
                "processed_count": 0,
                "unpublished_count": self.processed_files_count,
                "skipped_count": self.skipped_files_count,
                "skipped_details": self.skipped_files_log.copy(),
            }

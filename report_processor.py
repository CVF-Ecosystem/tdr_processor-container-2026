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

from utils.output_store import OutputBusyError, check_history, digest, output_lock, stage_outputs
from utils.report_versions import Versions, backfill, history_warnings, saved_at, voyage
from utils.source_history import matches_legacy, read_legacy_rows

try:
    import config
    from data_extractors import DataExtractor
    from utils.excel_handler import append_df_to_excel
    from utils.file_utils import backup_file
    from data_schema import normalize_qc_name as _normalize_qc_name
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
        self.versions = None
        self.backfilled = {}

        # Thread safety: prevent concurrent processing runs from corrupting shared state
        self._processing_lock: threading.Lock = threading.Lock()

        self.data_excel_dir.mkdir(parents=True, exist_ok=True)
        self.data_csv_dir.mkdir(parents=True, exist_ok=True)

    def _process_single_file(self, filepath: Path) -> bool:
        logging.info(
            f"=== Processing file: {filepath.name} (called from ReportProcessor) ==="
        )
        self.last_processing_error = None
        wb = None
        try:
            # Use the workbook content, including OOXML saved with an .xls suffix.
            if filepath.suffix.lower() == ".xls":
                with filepath.open("rb") as stream:
                    if stream.read(4) != bytes.fromhex("504b0304"):
                        self.last_processing_error = "Legacy XLS format. Save as XLSX before importing."
                        return False
                    stream.seek(0)
                    wb = openpyxl.load_workbook(stream, data_only=True)
            else:
                wb = openpyxl.load_workbook(filepath, data_only=True)
            ws = wb.active
            extractor = DataExtractor(ws, filepath)

            # --- BƯỚC 1: TRÍCH XUẤT TẤT CẢ DỮ LIỆU THÔ ---
            vessel_info: Dict[str, Any] = extractor.extract_vessel_info()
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
            delay_list_detailed: List[Dict[str, Any]] = extractor.extract_delay_details(
                extractor.reference_date_for_events
            )
            container_list_long: List[Dict[str, Any]] = (
                extractor.extract_container_details()
            )

            # --- BƯỚC 2: TÍNH TOÁN CHO VESSEL SUMMARY ---
            vessel_info = VesselTransformer.calculate_kpis(vessel_info)

            self.all_vessel_dfs.append(pd.DataFrame([vessel_info]))

            # --- BƯỚC 3: TẠO CÁC DATAFRAME CHI TIẾT ---
            df_qc = pd.DataFrame(initial_qc_list)

            # Tạo qc_productivity_df (dùng delay từ bảng productivity) - Giữ nguyên
            if not df_qc.empty:
                qc_productivity_df = df_qc.copy()
                qc_productivity_df["Net working (hrs)"] = qc_productivity_df.apply(
                    lambda row: round(
                        max(
                            0,
                            row.get("Gross working (hrs)", 0.0)
                            - row.get("Delay times (hrs)", 0.0),
                        ),
                        2,
                    ),
                    axis=1,
                )
                # Use "Net moves/h" to match QC_COLS_OUTPUT_ORDER in config
                qc_productivity_df["Net moves/h"] = qc_productivity_df.apply(
                    lambda row: round(row["Total Conts"] / row["Net working (hrs)"], 1)
                    if row["Net working (hrs)"] > 0
                    else 0.0,
                    axis=1,
                )
                self.all_qc_dfs.append(qc_productivity_df)

            # <<< LOGIC MỚI VÀ ĐÃ SỬA LỖI: Tạo qc_operator_df >>>
            if not df_qc.empty:
                qc_operator_df = df_qc.copy()
                qc_operator_df["ATB"] = vessel_info.get("ATB")
                qc_operator_df["ATD"] = vessel_info.get("ATD")

                # 1. Chuyển danh sách delay chi tiết thành DataFrame
                delay_details_df = pd.DataFrame(delay_list_detailed)

                # 2. Tính tổng delay cho mỗi QC từ bảng chi tiết
                qc_actual_delays = pd.Series(dtype=float)
                if not delay_details_df.empty:
                    # <<< SỬA LỖI: Chuẩn hóa tên QC trước khi groupby >>>
                    delay_details_df["QC_No_Normalized"] = delay_details_df[
                        "QC No."
                    ].apply(_normalize_qc_name)
                    qc_actual_delays = delay_details_df.groupby("QC_No_Normalized")[
                        "Duration (hrs)"
                    ].sum()

                # 3. Áp dụng tổng delay này vào bảng QC Operator
                def calculate_operator_qc_metrics(row):
                    # <<< SỬA LỖI: Chuẩn hóa tên QC trước khi tra cứu >>>
                    qc_no_normalized = _normalize_qc_name(row["QC No."])
                    actual_delay = qc_actual_delays.get(qc_no_normalized, 0.0)

                    # Đổi tên cột thành "Total Stop Time (hrs)"
                    row["Total Stop Time (hrs)"] = actual_delay
                    row["Net working (hrs)"] = round(
                        max(0, row.get("Gross working (hrs)", 0.0) - actual_delay), 2
                    )

                    if row["Net working (hrs)"] > 0 and row.get("Total Conts", 0) > 0:
                        row["Net moves/h"] = round(
                            row["Total Conts"] / row["Net working (hrs)"], 1
                        )
                    else:
                        row["Net moves/h"] = 0.0
                    return row

                df_qc_operator_final = qc_operator_df.apply(
                    calculate_operator_qc_metrics, axis=1
                )
                self.all_qc_operator_dfs.append(df_qc_operator_final)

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

    def restore_report(self, report_id):
        """Explicit restore, never invoked by an ordinary import or by Watch."""
        with output_lock(self.output_dir):
            _, hashes = check_history(self.output_dir)
            staged = ReportProcessor(output_dir=self.output_dir)
            staged.versions = Versions(self.output_dir, hashes)
            frames = staged.versions.restore(report_id)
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
        *, max_workers: int = 1,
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
                        overwrite, existing, hashes, pool,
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
    ) -> dict:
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

        def skip(path, reason, **details):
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
        versions = self.versions = Versions(self.output_dir, hashes)
        self.backfilled = {}
        legacy = existing_filenames - hashes.keys()
        verify = {p.name for p in input_file_paths if p.name in legacy}
        history = read_legacy_rows(self.output_dir, verify) if verify else {}
        known = {value: name for name, value in sorted(hashes.items())}
        retired = {v.sha256: v for v in versions.retired.values() if v.sha256}
        ordered = sorted(input_file_paths, key=lambda p: (p.name not in legacy, p.name not in existing_filenames))
        incoming = []
        seen = {}
        tasks = {}
        if pool:
            for idx, path in enumerate(ordered):
                if overwrite or path.name not in existing_filenames:
                    tasks[idx] = pool.submit(self._parse_isolated, path)

        def accept(report, worker):
            for dest, group in zip(self._groups(), worker._groups()):
                for frame in group:
                    if not frame.empty:
                        frame["Filename"] = report.alias
                    dest.append(frame)
            if report.sha256:
                self.source_hashes[report.alias] = report.sha256
            self.processed_files_count += 1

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
            previous = known.get(fingerprint)
            same = previous and versions.live[previous].source_name == name
            if fingerprint in seen or (previous and not (overwrite and same)) or fingerprint in retired:
                if not unchanged(path, fingerprint):
                    skip(path, "Tệp thay đổi trong lúc đọc. Hãy thử lại.", retryable=True)
                elif fingerprint in seen:
                    other = seen[fingerprint]
                    skip(path, f"Trùng nội dung với {other}. Chỉ tính một lần.", duplicate_of=other)
                elif same:
                    if not versions.live[previous].modified:
                        stamp = saved_at(path)
                        if stamp and unchanged(path, fingerprint):
                            self.source_hashes[previous] = fingerprint
                            self.backfilled[previous] = versions.live[previous].modified = stamp
                    skip(path, "Đã được xử lý trước đó")
                elif previous:
                    skip(path, f"Trùng nội dung với {previous}. Chỉ tính một lần.", duplicate_of=previous)
                else:
                    skip(path, f"Bản đã lưu trong lịch sử của {retired[fingerprint].source_name}. Muốn lấy lại, dùng chức năng phục hồi riêng.")
                continue

            if update_status_callback:
                update_status_callback(f"Processing...: {name} ({idx+1}/{total_files})")
            if parsed:
                worker, success, fingerprint = parsed
            else:
                # Keep the single-file parser on this instance for local hooks.
                worker = ReportProcessor(input_dir=self.input_dir, output_dir=self.output_dir)
                sizes = [len(group) for group in self._groups()]
                self.retryable_input = False
                self.last_processing_error = None
                success = self._process_single_file(path)
                worker.retryable_input = self.retryable_input
                worker.last_processing_error = self.last_processing_error
                for src, dest, size in zip(self._groups(), worker._groups(), sizes):
                    dest.extend(src[size:])
                    del src[size:]
            modified = saved_at(path) if success else None
            if success and fingerprint and not unchanged(path, fingerprint):
                skip(path, "Tệp thay đổi trong lúc đọc. Hãy thử lại.", retryable=True)
                continue
            if name in legacy:
                current = versions.live[name]
                if success and matches_legacy(name, worker._report_frames(), history):
                    current.sha256 = self.source_hashes[name] = fingerprint
                    current.modified = modified
                    self.backfilled[name] = modified
                    known[fingerprint] = name
                    if not overwrite:
                        skip(path, "Đã được xử lý trước đó")
                        continue
                    previous = name
                    same = True
                else:
                    skip(path, "Hồ sơ cũ chưa có mã đối chiếu. Nội dung khác hoặc chưa đọc được.",
                         retryable=worker.retryable_input)
                    continue
            if not success or not worker.all_vessel_dfs:
                reason = worker.last_processing_error or "Lỗi trong quá trình xử lý (xem tdr_processor.log)"
                if name in existing_filenames:
                    reason = "Nội dung đã thay đổi. " + reason
                skip(path, reason, retryable=worker.retryable_input)
                continue
            trip = voyage(worker.all_vessel_dfs[0].iloc[0])
            if fingerprint:
                seen[fingerprint] = name
            if same:
                current = versions.live[previous]
                if current.trip != trip:
                    skip(path, "Bộ đọc xác định chuyến khác trước. Cần đối chiếu.")
                    continue
                current.modified = modified
                versions.added[previous] = current
                accept(current, worker)
            else:
                incoming.append((versions.new(name, fingerprint, modified, trip), path, worker))

        for report, worker in versions.choose(incoming, skip):
            # A newer revision in this batch supersedes a same-byte reprocess.
            for alias in [k for k, v in versions.removed.items() if v.trip == report.trip and k in self.source_hashes]:
                self.source_hashes.pop(alias)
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
            try:
                coverage = history_warnings(self.output_dir)
            except (sqlite3.Error, OSError):
                coverage = [{"filename": "", "reason": "Chưa xác minh đủ chi tiết."}]
            if coverage:
                result_message += "\nTổng tạm tính. Cần đối chiếu " + ", ".join(dict.fromkeys(c["filename"] for c in coverage))
            end_total_time = time_module.perf_counter()
            time_taken = end_total_time - start_total_time

            logging.info(
                f"Tổng thời gian xử lý {self.processed_files_count} file mới: {time_taken:.2f} giây"
            )

            return {
                "message": result_message,
                "replacements": versions.messages,
                "data_warnings": coverage,
                "time_taken": time_taken,
                "processed_count": self.processed_files_count,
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

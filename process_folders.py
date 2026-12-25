"""Produce separate reports for immediate child folders without moving inputs."""
import argparse
import csv
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from openpyxl import load_workbook

from core_processor import auto_process_input_folder, excel_candidates
from utils.sqlite_uri import sqlite_uri


def verify_exports(destination, expected):
    """For a fresh batch, each accepted filename must appear once in each summary."""
    with (destination / "data_csv/vessel_summary.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        csv_names = Counter(row["Filename"] for row in csv.DictReader(stream))
    with closing(load_workbook(
        destination / "data_excel/master_vessel_summary.xlsx", read_only=True
    )) as book:
        rows = book["Vessel Summary"].values
        column = next(rows).index("Filename")
        excel_names = Counter(row[column] for row in rows)
    uri = sqlite_uri(destination / "tdr_master.db", "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db_names = Counter(row[0] for row in db.execute("SELECT Filename FROM vessel_summary"))
    for label, names in (("CSV", csv_names), ("Excel", excel_names), ("SQLite", db_names)):
        if names != expected:
            raise ValueError(f"{label} summary does not match the {sum(expected.values())} accepted files")


def process_folders(source: Path, destination: Path):
    source, destination = source.resolve(), destination.resolve()
    if destination.is_relative_to(source):
        raise ValueError("Choose a new output directory outside the input tree.")
    if excel_candidates(source):
        raise ValueError("Process top-level workbooks separately before using folder mode.")
    folders = {}
    for path in sorted(source.iterdir()):
        if not path.is_dir() or path.is_symlink() or path.resolve() != path:
            continue
        if path.name.casefold() == "duplicates":
            continue
        files = excel_candidates(path)
        if files:
            folders[path] = files
    if not folders:
        raise ValueError("No Excel files in immediate child folders.")
    destination.mkdir(parents=True, exist_ok=False)
    batches = {}
    for folder, files in folders.items():
        target = destination / folder.name
        report = {"processed_count": 0, "skipped_count": len(files), "errors": []}
        try:
            report = auto_process_input_folder(folder, target, check_duplicates=False)
            if not report.get("export_failed"):
                accepted = Counter(p.name for p in files)
                for item in report.get("skipped_details", []):
                    accepted[item["filename"]] -= 1
                if (sum(accepted.values()) != report["processed_count"]
                        or report["processed_count"] + report["skipped_count"] != len(files)):
                    raise ValueError("Input counts do not reconcile")
                if report["processed_count"]:
                    verify_exports(target, accepted)
        except Exception as exc:
            report["export_failed"] = True
            report["message"] = f"Batch failed: {exc}"
            report.setdefault("errors", []).append(report["message"])
        batches[folder.name] = report
    return batches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        batches = process_folders(args.source, args.destination)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    for folder, report in batches.items():
        status = "EXPORT FAILED" if report.get("export_failed") else "processed"
        print(folder, status, report["processed_count"], "skipped", report["skipped_count"])
        for error in report.get("errors", []):
            print("  ", error, file=sys.stderr)
    return int(any(r["skipped_count"] or r.get("errors") or r.get("export_failed")
                   for r in batches.values()))


if __name__ == "__main__":
    raise SystemExit(main())

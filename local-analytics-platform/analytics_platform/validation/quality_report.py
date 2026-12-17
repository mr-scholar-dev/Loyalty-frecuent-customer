"""Dataset-level data-quality report (plan Module 3 outputs)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..config import Settings
from ..ingestion.xlsx import write_xlsx
from ..storage.database import Database, q, table_name


@dataclass
class QualityReport:
    dataset: str
    summary: pd.DataFrame
    by_column: pd.DataFrame
    issues: pd.DataFrame
    quarantine: pd.DataFrame
    trend: pd.DataFrame

    def export(self, path: str | Path) -> Path:
        """Write all sections to one Excel workbook (built-in writer, no extra packages)."""
        path = Path(path).with_suffix(".xlsx")
        path.parent.mkdir(parents=True, exist_ok=True)
        write_xlsx(path, {"summary": self.summary.reset_index(), "by_column": self.by_column,
                          "issues": self.issues, "quarantine": self.quarantine, "trend": self.trend})
        return path


def build_quality_report(db: Database, settings: Settings, dataset: str, issue_limit: int = 5000) -> QualityReport:
    meta = db.get_dataset(dataset)
    if meta is None:
        raise KeyError(f"Unknown dataset '{dataset}'")
    silver_n = db.row_count(table_name("silver", dataset))
    quarantine_n = db.row_count(table_name("quarantine", dataset))
    total = silver_n + quarantine_n
    gold = q(table_name("gold", dataset))
    duplicates = int(db.execute(f'SELECT COUNT(*) FROM {gold} WHERE "_is_duplicate"').fetchone()[0])

    issues = db.query_df(
        "SELECT qi.*, fh.file_name FROM quality_issues qi JOIN file_history fh USING (file_id) "
        "WHERE qi.dataset = ? AND fh.status = 'ingested' ORDER BY fh.processed_at, qi.source_row LIMIT ?",
        (dataset, issue_limit),
    )
    counts = db.query_df(
        "SELECT qi.category, qi.severity, COUNT(*) AS n FROM quality_issues qi JOIN file_history fh USING (file_id) "
        "WHERE qi.dataset = ? AND fh.status = 'ingested' GROUP BY qi.category, qi.severity",
        (dataset,),
    )
    warnings = int(counts.loc[counts["severity"] == "warning", "n"].sum()) if not counts.empty else 0

    files = db.query_df(
        "SELECT file_name, processed_at, modified_at, rows_read, rows_loaded, rows_quarantined "
        "FROM file_history WHERE dataset = ? AND status = 'ingested' ORDER BY processed_at",
        (dataset,),
    )
    timeliness = "not configured"
    rule = settings.rule_by_name(dataset)
    if rule and rule.max_file_age_hours and not files.empty:
        last = pd.to_datetime(files["modified_at"]).max()
        age_h = (datetime.now() - last.to_pydatetime()).total_seconds() / 3600
        timeliness = (f"OK (last file {age_h:.1f} h ago)" if age_h <= rule.max_file_age_hours
                      else f"LATE: last file {age_h:.1f} h ago (limit {rule.max_file_age_hours} h)")

    summary = pd.DataFrame(
        [
            ("Records received", total),
            ("Valid records (silver)", silver_n),
            ("Quarantined records", quarantine_n),
            ("Quality score (% valid)", round(silver_n / total * 100, 2) if total else None),
            ("Duplicate records flagged", duplicates),
            ("Warnings", warnings),
            ("Files ingested", len(files)),
            ("Timeliness", timeliness),
        ],
        columns=["metric", "value"],
    ).set_index("metric")

    silver_cols = [c[0] for c in meta["columns"]]
    rows = []
    for col, dtype, _fmt in meta["columns"]:
        missing = int(db.execute(f"SELECT COUNT(*) FROM {q(table_name('silver', dataset))} WHERE {q(col)} IS NULL")
                      .fetchone()[0])
        col_issues = issues[issues["column_name"] == col] if not issues.empty else issues
        rows.append({
            "column": col,
            "type": dtype,
            "missing": missing,
            "missing_pct": round(missing / silver_n * 100, 2) if silver_n else 0.0,
            "critical_issues": int((col_issues["severity"] == "critical").sum()) if not col_issues.empty else 0,
            "warnings": int((col_issues["severity"] == "warning").sum()) if not col_issues.empty else 0,
        })
    by_column = pd.DataFrame(rows)
    by_column = by_column[by_column["column"].isin(silver_cols)]

    quarantine = db.load_layer("quarantine", dataset)
    trend = files.assign(
        pct_quarantined=lambda f: (f["rows_quarantined"] / f["rows_read"].where(f["rows_read"] > 0) * 100).round(2)
    )
    return QualityReport(dataset, summary, by_column.reset_index(drop=True), issues, quarantine, trend)

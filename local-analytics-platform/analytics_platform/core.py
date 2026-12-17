"""Facade used by the notebook and dashboard.

Keeps the UI free of business logic: every UI action maps to one method here,
and every method is usable directly from a notebook cell.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import pandas as pd

from .analytics import anomaly_detection, correlations, descriptive, distributions
from .config import Settings, load_settings
from .ingestion.file_monitor import FolderMonitor
from .ingestion.file_reader import read_bytes
from .ingestion.ingestion_manager import FileResult, IngestionManager
from .ingestion.xlsx import write_xlsx
from .storage.database import Database, table_name
from .transformation.standardization import cast_series, infer_type, normalize_missing, standardize_column_names
from .validation.quality_report import QualityReport, build_quality_report

EXPORT_FORMATS = ("csv", "xlsx", "parquet")

FILTER_OPS = ("==", "!=", ">", ">=", "<", "<=", "contains", "is missing", "is not missing")


def filter_records(df: pd.DataFrame, column: str, op: str, value: str) -> pd.DataFrame:
    """Filter without eval(): the value is converted to the column's type."""
    s = df[column]
    if op == "is missing":
        return df[s.isna()]
    if op == "is not missing":
        return df[s.notna()]
    if op == "contains":
        return df[s.astype(str).str.contains(value, case=False, na=False, regex=False)]
    target: Any = value
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        target = float(value)
    elif pd.api.types.is_datetime64_any_dtype(s):
        target = pd.Timestamp(value)
    ops: dict[str, Callable[[pd.Series], pd.Series]] = {
        "==": lambda x: x == target, "!=": lambda x: x != target, ">": lambda x: x > target,
        ">=": lambda x: x >= target, "<": lambda x: x < target, "<=": lambda x: x <= target,
    }
    return df[ops[op](s).fillna(False).astype(bool)]


def configure_logging(log_file: Path, level: int = logging.INFO) -> None:
    logger = logging.getLogger("analytics_platform")
    logger.setLevel(level)
    target = str(log_file)
    if any(getattr(h, "baseFilename", None) == target for h in logger.handlers):
        return
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)


class AnalyticsPlatform:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        configure_logging(settings.log_file)
        for folder in settings.watch_folders:
            folder.path.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.database_path)
        self.manager = IngestionManager(settings, self.db)
        self.monitor: FolderMonitor | None = None
        self._cache: dict[tuple[Any, ...], Any] = {}

    @classmethod
    def from_config(cls, path: str | Path | None = None, **overrides: Any) -> "AnalyticsPlatform":
        return cls(load_settings(path, overrides or None))

    # Pipeline ---------------------------------------------------------------
    def scan(self) -> pd.DataFrame:
        """Batch/automatic mode: process new or modified files in watched folders."""
        results = self.manager.scan()
        self._cache.clear()
        return self.results_frame(results)

    def ingest_file(self, path: str | Path) -> pd.DataFrame:
        """Manual mode: add one file to the pipeline."""
        result = self.manager.ingest_file(path)
        self._cache.clear()
        return self.results_frame([result])

    @staticmethod
    def results_frame(results: list[FileResult]) -> pd.DataFrame:
        cols = ["file_name", "status", "dataset", "rows_read", "rows_loaded", "rows_quarantined", "message"]
        return pd.DataFrame([r.as_dict() for r in results], columns=cols + ["path", "file_id"])[cols]

    def start_monitor(self, interval_seconds: float | None = None,
                      on_results: Callable[[list[FileResult]], None] | None = None) -> FolderMonitor:
        """Scheduled mode: re-scan the watched folders every ``interval_seconds``."""
        interval = interval_seconds or float(self.settings.monitor["poll_interval_seconds"])

        def _wrapped(results: list[FileResult]) -> None:
            if any(r.status not in ("skipped", "pending") for r in results):
                self._cache.clear()
            if on_results:
                on_results(results)

        if self.monitor and self.monitor.running:
            self.monitor.stop()
        self.monitor = FolderMonitor(self.manager, interval, _wrapped)
        self.monitor.start()
        return self.monitor

    def stop_monitor(self) -> None:
        if self.monitor:
            self.monitor.stop()

    # Catalog / status -----------------------------------------------------------
    def datasets(self) -> list[str]:
        return self.db.list_datasets()

    def status(self) -> pd.DataFrame:
        rows = []
        for name in self.datasets():
            meta = self.db.get_dataset(name)
            last = self.db.execute(
                "SELECT MAX(processed_at), COUNT(*) FROM file_history WHERE dataset = ? AND status = 'ingested'", (name,)
            ).fetchone()
            rows.append({
                "dataset": name,
                "rule": meta["rule"] if meta else None,
                "columns": len(meta["columns"]) if meta else 0,
                "valid_records": self.db.row_count(table_name("silver", name)),
                "quarantined": self.db.row_count(table_name("quarantine", name)),
                "files": last[1],
                "last_ingested_utc": last[0],
            })
        return pd.DataFrame(rows, columns=["dataset", "rule", "columns", "valid_records", "quarantined", "files",
                                           "last_ingested_utc"])

    def history(self, limit: int = 500) -> pd.DataFrame:
        return self.db.query_df(
            "SELECT processed_at AS processed_utc, file_name, status, dataset, rows_read, rows_loaded, "
            "rows_quarantined, message, sha256, config_hash, path FROM file_history "
            "ORDER BY processed_at DESC, rowid DESC LIMIT ?",
            (int(limit),),
        )

    def lineage(self, file_name: str) -> pd.DataFrame:
        """Transformation log (data lineage) for every processing of ``file_name``."""
        return self.db.query_df(
            "SELECT fh.processed_at, fh.status, tl.step_no, tl.step, tl.detail FROM transform_log tl "
            "JOIN file_history fh USING (file_id) WHERE fh.file_name = ? ORDER BY fh.processed_at, tl.step_no",
            (file_name,),
        )

    # Data access ---------------------------------------------------------------
    def load(self, dataset: str, layer: str = "gold", columns: list[str] | None = None,
             limit: int | None = None) -> pd.DataFrame:
        key = ("load", dataset, layer, tuple(columns or ()), limit)
        if key not in self._cache:
            self._cache[key] = self.db.load_layer(layer, dataset, columns, limit)
        return self._cache[key].copy()

    def columns(self, dataset: str) -> list[tuple[str, str]]:
        meta = self.db.get_dataset(dataset)
        return [(c[0], c[1]) for c in meta["columns"]] if meta else []

    def quality_report(self, dataset: str) -> QualityReport:
        return build_quality_report(self.db, self.settings, dataset)

    # Analysis shortcuts -----------------------------------------------------------
    def describe(self, dataset: str, columns: list[str] | None = None) -> pd.DataFrame:
        df = self.load(dataset)
        return descriptive.describe(df, columns, list(self.settings.analysis["percentiles"]))

    def normality(self, dataset: str, column: str) -> distributions.NormalityResult:
        return distributions.normality(self.load(dataset)[column])

    def correlations(self, dataset: str, columns: list[str] | None = None, method: str = "pearson") -> pd.DataFrame:
        df = self.load(dataset)
        cols = columns or descriptive.numeric_columns(df)
        return correlations.correlation_table(df, cols, method)

    def outliers(self, dataset: str, column: str, method: str = "iqr", **kwargs: Any) -> pd.DataFrame:
        a = self.settings.analysis
        kwargs.setdefault("k", float(a["outlier_iqr_k"]))
        kwargs.setdefault("z_threshold", float(a["outlier_modified_z"]))
        return anomaly_detection.outlier_report(self.load(dataset), column, method, **kwargs)

    # Export ---------------------------------------------------------------------
    def export(self, dataset: str, fmt: str = "csv", drop_duplicates: bool = False,
               include_lineage: bool = True) -> Path:
        """Export validated (silver) records. Duplicates are only dropped on request."""
        if fmt not in EXPORT_FORMATS:
            raise ValueError(f"fmt must be one of {EXPORT_FORMATS}")
        df = self.db.load_layer("gold", dataset)
        if drop_duplicates:
            df = df[~df["_is_duplicate"]]
        if not include_lineage:
            df = df[[c for c in df.columns if not c.startswith("_")]]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = "_dedup" if drop_duplicates else ""
        path = self.settings.export_dir / f"{dataset}{suffix}_{stamp}.{fmt}"
        path.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "csv":
            df.to_csv(path, index=False)
        elif fmt == "xlsx":
            write_xlsx(path, {dataset[:31]: df})
        else:
            df.to_parquet(path, index=False)
        logging.getLogger("analytics_platform").info("Exported %s (%d rows) to %s", dataset, len(df), path)
        return path

    def export_quality_report(self, dataset: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return self.quality_report(dataset).export(self.settings.export_dir / f"{dataset}_quality_{stamp}")

    def close(self) -> None:
        self.stop_monitor()
        self.db.close()


def explore_file(path: str | Path, settings: Settings | None = None) -> tuple[pd.DataFrame, dict[str, str]]:
    """EDA mode for a file already in the notebook's file browser (no upload widget needed)."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"{p} not found. Upload it with the file browser first.")
    return load_for_exploration(p.read_bytes(), p.name, settings)


def load_for_exploration(data: bytes, file_name: str, settings: Settings | None = None) -> tuple[pd.DataFrame, dict[str, str]]:
    """EDA mode: parse an uploaded file in memory, WITHOUT touching the pipeline.

    Applies the same standardisation and type inference as the pipeline.
    Values that do not parse become missing here and are counted in the
    returned notes, because nothing is stored.
    """
    s = settings or load_settings()
    raw = read_bytes(data, file_name, delimiter=s.ingestion["csv_delimiter"],
                     encodings=list(s.ingestion["encodings"]), excel_sheet=s.ingestion["excel_sheet"])
    std, _ = standardize_column_names(list(raw.columns))
    raw.columns = std
    norm, _ = normalize_missing(raw, list(s.transformation["null_tokens"]), bool(s.transformation["strip_whitespace"]))
    out = pd.DataFrame(index=norm.index)
    notes: dict[str, str] = {}
    for col in std:
        t = infer_type(norm[col], float(s.transformation["type_inference_threshold"]), list(s.transformation["date_formats"]))
        out[col], invalid = cast_series(norm[col], t.dtype, t.date_format)
        msg = t.dtype
        if int(invalid.sum()):
            msg += f" ({int(invalid.sum())} unreadable values set to missing)"
        notes[col] = msg
    return out, notes

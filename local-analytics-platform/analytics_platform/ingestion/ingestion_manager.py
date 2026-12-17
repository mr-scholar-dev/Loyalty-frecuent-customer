"""Ingestion pipeline: discover -> read -> standardise -> validate -> store.

Guarantees (see tests/test_acceptance.py):
* source files are opened read-only and never modified;
* identical content is ingested once (SHA-256 fingerprint), even if renamed;
* files with a different structure are never silently combined;
* records failing critical checks are quarantined with reasons, not dropped;
* each file is loaded in a single transaction: a failure leaves the existing
  analytical data exactly as it was.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..config import Settings
from ..storage.database import Database, table_name, utc_now
from ..transformation.cleaning import apply_unit_conversions
from ..transformation.schema_mapping import SchemaMismatchError, apply_column_mapping, schema_signature
from ..transformation.standardization import (
    cast_series,
    infer_type,
    normalize_missing,
    sanitize_identifier,
    standardize_column_names,
)
from ..validation import quality_checks as qc
from ..validation.schema_validator import validate_schema
from .file_reader import FileReadError, is_ignored, read_bytes, sha256_bytes

PIPELINE_VERSION = "0.1.0"
MAX_AUTOMATIC_RETRIES = 3  # unexpected failures (e.g. file locked) are retried by later scans
log = logging.getLogger("analytics_platform.ingestion")

INGESTED, DUPLICATE, REJECTED, FAILED, SKIPPED, PENDING, SUPERSEDED = (
    "ingested",
    "duplicate",
    "rejected",
    "failed",
    "skipped",
    "pending",
    "superseded",
)


def new_file_id() -> str:
    """Time-ordered unique id: sorting by it reproduces ingestion order."""
    return f"{time.time_ns():016x}-{uuid.uuid4().hex[:8]}"


@dataclass
class FileResult:
    path: str
    file_name: str
    status: str
    dataset: str | None = None
    rows_read: int = 0
    rows_loaded: int = 0
    rows_quarantined: int = 0
    message: str = ""
    file_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class IngestionManager:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    # Discovery ------------------------------------------------------------
    def discover(self) -> list[Path]:
        found: dict[str, Path] = {}
        for folder in self.settings.watch_folders:
            if not folder.path.exists():
                log.warning("Watched folder does not exist: %s", folder.path)
                continue
            iterator = folder.path.rglob("*") if folder.recursive else folder.path.glob("*")
            for p in iterator:
                if p.is_file() and p.suffix.lower() in self.settings.file_types and not is_ignored(p):
                    found[str(p.resolve())] = p.resolve()
        return [found[k] for k in sorted(found)]

    def scan(self) -> list[FileResult]:
        """Process every new or modified file in the watched folders (batch mode)."""
        results = [self.process_path(p) for p in self.discover()]
        if any(r.status not in (SKIPPED, PENDING) for r in results):
            self.db.persist()
        return results

    def ingest_file(self, path: str | Path) -> FileResult:
        """Manual mode: process a single file now (settle time ignored)."""
        result = self.process_path(Path(path).resolve(), ignore_settle=True, force=True)
        if result.status not in (SKIPPED, PENDING):
            self.db.persist()
        return result

    # Per-file processing ---------------------------------------------------
    def process_path(self, path: Path, ignore_settle: bool = False, force: bool = False) -> FileResult:
        name = path.name
        try:
            stat = path.stat()
        except OSError as exc:
            return FileResult(str(path), name, FAILED, message=f"cannot access file: {exc}")
        settle = float(self.settings.ingestion["settle_seconds"])
        if not ignore_settle and time.time() - stat.st_mtime < settle:
            return FileResult(str(path), name, PENDING, message="file is still being written; will retry")

        data = path.read_bytes()  # read-only
        sha = sha256_bytes(data)
        modified_at = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

        prior = self.db.query_df(
            "SELECT file_id, path, status, config_hash FROM file_history WHERE sha256 = ?", (sha,)
        )
        if not prior.empty:
            same_path = prior[prior["path"] == str(path)]
            if (prior["status"] == INGESTED).any():
                if not same_path.empty:
                    return FileResult(str(path), name, SKIPPED, message="already ingested")
                first = prior[prior["status"] == INGESTED].iloc[0]
                return self._record_simple(
                    path, sha, stat.st_size, modified_at, DUPLICATE,
                    f"identical content already ingested from {Path(first['path']).name}",
                )
            same_cfg = same_path[same_path["config_hash"] == self.settings.config_hash]
            if not force and (same_cfg["status"] == REJECTED).any():
                # Rejections are deterministic: retry only when the rules change.
                return FileResult(str(path), name, SKIPPED, message="previously rejected; configuration unchanged")
            if not force and int((same_cfg["status"] == FAILED).sum()) >= MAX_AUTOMATIC_RETRIES:
                return FileResult(str(path), name, SKIPPED,
                                  message=f"failed {MAX_AUTOMATIC_RETRIES} times; use ingest_file() to retry")

        return self._ingest(data, path, sha, stat.st_size, modified_at)

    def _record_simple(
        self, path: Path, sha: str, size: int, modified_at: str, status: str, message: str, dataset: str | None = None
    ) -> FileResult:
        file_id = new_file_id()
        with self.db.transaction():
            self._insert_history(file_id, path, sha, size, modified_at, dataset, status, 0, 0, 0, message)
        level = logging.WARNING if status in (REJECTED, FAILED) else logging.INFO
        log.log(level, "%s %s: %s", status.upper(), path.name, message)
        return FileResult(str(path), path.name, status, dataset, message=message, file_id=file_id)

    def _insert_history(
        self, file_id: str, path: Path, sha: str, size: int, modified_at: str, dataset: str | None,
        status: str, rows_read: int, rows_loaded: int, rows_quarantined: int, message: str,
    ) -> None:
        self.db.execute(
            "INSERT INTO file_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, str(path), path.name, sha, size, modified_at, dataset, status, rows_read, rows_loaded,
             rows_quarantined, message, self.settings.config_hash, PIPELINE_VERSION, utc_now()),
        )

    def _auto_dataset_name(self, file_name: str, signature: str) -> str:
        base = sanitize_identifier(Path(file_name).stem, fallback="dataset")
        base = re.sub(r"(_\d+)+$", "", base) or "dataset"
        existing = self.db.get_dataset(base)
        if existing is None and self.settings.rule_by_name(base) is None:
            return base
        return f"{base}_{signature[:6]}"

    def _ingest(self, data: bytes, path: Path, sha: str, size: int, modified_at: str) -> FileResult:
        s = self.settings
        steps: list[tuple[str, str]] = []
        try:
            raw = read_bytes(
                data, path.name,
                delimiter=s.ingestion["csv_delimiter"],
                encodings=list(s.ingestion["encodings"]),
                excel_sheet=s.ingestion["excel_sheet"],
            )
        except FileReadError as exc:
            return self._record_simple(path, sha, size, modified_at, REJECTED, str(exc))

        original_cols = list(raw.columns)
        std_cols, col_map = standardize_column_names(original_cols)
        raw.columns = std_cols
        steps.append(("standardize_columns", json.dumps(col_map)))

        rule = s.rule_for(path.name)
        try:
            if rule:
                raw, applied = apply_column_mapping(raw, rule.column_mapping)
                if applied:
                    steps.append(("column_mapping", json.dumps(applied)))
                dataset = rule.name
            else:
                if not s.ingestion["auto_create_datasets"]:
                    raise SchemaMismatchError(
                        f"'{path.name}' matches no dataset rule and auto_create_datasets is false"
                    )
                sig = schema_signature(list(raw.columns))
                dataset = self.db.find_dataset_by_signature(sig) or self._auto_dataset_name(path.name, sig)
            meta = self.db.get_dataset(dataset)
            expected: list[str] | None = None
            if rule and rule.expected_columns:
                expected = list(rule.expected_columns)
            elif meta:
                expected = list(meta["source_columns"])
            validate_schema(list(raw.columns), expected, dataset, path.name)
        except SchemaMismatchError as exc:
            return self._record_simple(path, sha, size, modified_at, REJECTED, str(exc))

        if expected:
            raw = raw[[sanitize_identifier(c) for c in expected]]
        source_columns = list(raw.columns)
        signature = schema_signature(source_columns)

        file_id = new_file_id()
        now = utc_now()
        raw = raw.reset_index(drop=True)
        raw.insert(len(raw.columns), "_source_row", range(1, len(raw) + 1))
        lineage = {"_file_id": file_id, "_ingested_at": now}

        norm, n_missing = normalize_missing(
            raw[source_columns], list(s.transformation["null_tokens"]), bool(s.transformation["strip_whitespace"])
        )
        norm["_source_row"] = raw["_source_row"]
        steps.append(("normalize_missing", f"{n_missing} cells converted to missing"))

        # Types: reuse the dataset's established types; infer only for new datasets.
        if meta:
            specs = {c[0]: (c[1], c[2]) for c in meta["columns"]}
        else:
            specs = {}
            for col in source_columns:
                inferred = infer_type(
                    norm[col], float(s.transformation["type_inference_threshold"]), list(s.transformation["date_formats"])
                )
                specs[col] = (inferred.dtype, inferred.date_format)
                if inferred.note:
                    steps.append(("type_inference_note", f"{col}: {inferred.note}"))
        steps.append(("types", json.dumps({c: specs[c][0] for c in source_columns})))

        typed = pd.DataFrame({"_source_row": norm["_source_row"]})
        invalid: dict[str, pd.Series] = {}
        for col in source_columns:
            dtype, fmt = specs[col]
            typed[col], invalid[col] = cast_series(norm[col], dtype, fmt)
        typed = typed[source_columns + ["_source_row"]]
        dtypes = {c: specs[c][0] for c in source_columns}

        issues: list[qc.Issue] = qc.check_type_validity(norm, invalid, dtypes)
        if rule and rule.unit_conversions:
            typed, dtypes, conv_log = apply_unit_conversions(typed, dtypes, rule.unit_conversions)
            steps.extend(("unit_conversion", line) for line in conv_log)
        if rule:
            issues += qc.check_required(typed, rule.required_columns)
            issues += qc.check_ranges(typed, rule.ranges)
            issues += qc.check_allowed_values(typed, rule.allowed_values)
            issues += qc.check_consistency(typed, rule.consistency)
        issues += qc.check_duplicates(typed, rule.unique_key if rule else ())

        silver_columns = [c for c in typed.columns if c != "_source_row"]
        if meta:
            known = [c[0] for c in meta["columns"]]
            missing_derived = [c for c in known if c not in silver_columns]
            for c in missing_derived:  # e.g. conversion column whose source was absent
                typed[c] = None
            silver_columns = known

        critical_rows: dict[int, list[str]] = {}
        for issue in issues:
            if issue.severity == qc.CRITICAL and issue.source_row is not None:
                critical_rows.setdefault(issue.source_row, []).append(
                    f"{issue.column or 'record'}: {issue.message}" + (f" ({issue.value})" if issue.value else "")
                )
        bad = raw["_source_row"].isin(list(critical_rows))
        steps.append(("quarantine", f"{int(bad.sum())} records failed critical checks"))

        bronze = raw[source_columns + ["_source_row"]].assign(**lineage)
        silver = typed.loc[~bad.values, silver_columns + ["_source_row"]].assign(**lineage)
        quarantine = raw.loc[bad.values, source_columns + ["_source_row"]].assign(**lineage)
        quarantine["_reasons"] = quarantine["_source_row"].map(lambda r: "; ".join(critical_rows[int(r)]))

        silver_dtypes = dict(dtypes)
        try:
            with self.db.transaction():
                if s.ingestion["modified_file_policy"] == "replace":
                    self._supersede_previous_versions(path, file_id)
                if meta is None:
                    columns_spec = [(c, dtypes[c], specs[c][1] if c in specs else None) for c in silver_columns]
                    self.db.create_dataset(
                        dataset, signature, source_columns, columns_spec, rule.name if rule else None,
                        [sanitize_identifier(k) for k in rule.unique_key] if rule else None,
                    )
                self.db.insert_frame(table_name("bronze", dataset), bronze, {})
                self.db.insert_frame(table_name("silver", dataset), silver, silver_dtypes)
                self.db.insert_frame(table_name("quarantine", dataset), quarantine, {})
                self.db.con.executemany(
                    "INSERT INTO quality_issues VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(file_id, dataset, i.source_row, i.column, i.check, i.category, i.severity, i.message, i.value)
                     for i in issues],
                )
                self.db.con.executemany(
                    "INSERT INTO transform_log VALUES (?, ?, ?, ?, ?)",
                    [(file_id, n, step, detail, now) for n, (step, detail) in enumerate(steps, start=1)],
                )
                msg = f"{len(silver)} records loaded, {len(quarantine)} quarantined"
                warnings = sum(1 for i in issues if i.severity == qc.WARNING)
                if warnings:
                    msg += f", {warnings} warnings"
                self._insert_history(file_id, path, sha, size, modified_at, dataset, INGESTED,
                                     len(raw), len(silver), len(quarantine), msg)
        except Exception as exc:  # noqa: BLE001 - any failure must roll back and be reported
            log.exception("Ingestion of %s failed; transaction rolled back", path.name)
            return self._record_simple(
                path, sha, size, modified_at, FAILED,
                f"processing failed and was rolled back ({type(exc).__name__}: {exc})", dataset,
            )
        log.info("INGESTED %s -> %s: %s", path.name, dataset, msg)
        return FileResult(str(path), path.name, INGESTED, dataset, len(raw), len(silver), len(quarantine), msg, file_id)

    def _supersede_previous_versions(self, path: Path, new_file_id: str) -> None:
        """A modified file replaces its previous version in silver/quarantine.
        Bronze keeps every version (raw data is never deleted)."""
        old = self.db.query_df(
            "SELECT file_id, dataset FROM file_history WHERE path = ? AND status = ?", (str(path), INGESTED)
        )
        for _, row in old.iterrows():
            for layer in ("silver", "quarantine"):
                tbl = table_name(layer, row["dataset"])
                if self.db.table_exists(tbl):
                    self.db.execute(f'DELETE FROM "{tbl}" WHERE "_file_id" = ?', (row["file_id"],))
            self.db.execute(
                "UPDATE file_history SET status = ?, message = ? WHERE file_id = ?",
                (SUPERSEDED, f"replaced by newer version {new_file_id[:8]}", row["file_id"]),
            )

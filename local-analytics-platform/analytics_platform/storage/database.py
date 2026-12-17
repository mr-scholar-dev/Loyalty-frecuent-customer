"""Analytical storage (bronze / silver / gold / quarantine) on SQLite.

Design notes
------------
* SQLite ships with Python, including the Pyodide build used by JupyterLite, so
  the platform needs no native database driver.
* The database runs **in memory** and is persisted as a single file with an
  atomic write (temp file + rename) after each successful batch. Browser storage
  in JupyterLite does not support the file locking a live on-disk database
  needs; this approach works the same there and in desktop Jupyter.
* Each file is ingested inside one transaction. If anything fails, the
  transaction is rolled back and nothing is persisted, so existing analytical
  data cannot be corrupted by a failed import.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..transformation.standardization import BOOLEAN, DOUBLE, TIMESTAMP, VARCHAR

SQL_TYPES = {DOUBLE: "REAL", BOOLEAN: "INTEGER", TIMESTAMP: "TEXT", VARCHAR: "TEXT"}
LINEAGE_COLUMNS = ("_file_id", "_source_row", "_ingested_at")

_CATALOG_DDL = [
    """CREATE TABLE IF NOT EXISTS datasets (
        name TEXT PRIMARY KEY,
        signature TEXT NOT NULL,
        source_columns_json TEXT NOT NULL,
        columns_json TEXT NOT NULL,
        rule TEXT,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS file_history (
        file_id TEXT PRIMARY KEY,
        path TEXT NOT NULL,
        file_name TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size_bytes INTEGER,
        modified_at TEXT,
        dataset TEXT,
        status TEXT NOT NULL,
        rows_read INTEGER DEFAULT 0,
        rows_loaded INTEGER DEFAULT 0,
        rows_quarantined INTEGER DEFAULT 0,
        message TEXT,
        config_hash TEXT,
        pipeline_version TEXT,
        processed_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_file_history_sha ON file_history(sha256)",
    "CREATE INDEX IF NOT EXISTS ix_file_history_path ON file_history(path)",
    """CREATE TABLE IF NOT EXISTS transform_log (
        file_id TEXT NOT NULL,
        step_no INTEGER NOT NULL,
        step TEXT NOT NULL,
        detail TEXT,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS quality_issues (
        file_id TEXT NOT NULL,
        dataset TEXT NOT NULL,
        source_row INTEGER,
        column_name TEXT,
        check_name TEXT NOT NULL,
        category TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        value TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_quality_issues_ds ON quality_issues(dataset)",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def q(identifier: str) -> str:
    """Quote an SQL identifier."""
    return '"' + str(identifier).replace('"', '""') + '"'


def table_name(layer: str, dataset: str) -> str:
    return f"{layer}__{dataset}"


def _py_value(v: Any, dtype: str) -> Any:
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, float) and np.isnan(v):
        return None
    if dtype == "integer":
        return int(v)
    if dtype == DOUBLE:
        return float(v)
    if dtype == BOOLEAN:
        return int(bool(v))
    if dtype == TIMESTAMP:
        return pd.Timestamp(v).strftime("%Y-%m-%d %H:%M:%S")
    return str(v)


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.con = sqlite3.connect(":memory:", isolation_level=None)
        if self.path and self.path.exists():
            self._load(self.path.read_bytes())
        for ddl in _CATALOG_DDL:
            self.con.execute(ddl)

    # Persistence -------------------------------------------------------
    def _load(self, data: bytes) -> None:
        if hasattr(self.con, "deserialize"):
            self.con.deserialize(data)
            return
        with tempfile.TemporaryDirectory() as tmp:  # Python < 3.11 fallback
            p = Path(tmp) / "load.sqlite"
            p.write_bytes(data)
            src = sqlite3.connect(p)
            src.backup(self.con)
            src.close()

    def _dump(self) -> bytes:
        if hasattr(self.con, "serialize"):
            return bytes(self.con.serialize())
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dump.sqlite"
            dst = sqlite3.connect(p)
            self.con.backup(dst)
            dst.close()
            return p.read_bytes()

    def persist(self) -> None:
        """Write the whole database to ``self.path`` atomically."""
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = self._dump()
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(data)
        try:
            os.replace(tmp, self.path)
        except OSError:  # some browser file systems lack atomic rename
            self.path.write_bytes(data)
            tmp.unlink(missing_ok=True)

    def close(self) -> None:
        self.con.close()

    # Transactions & queries -------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.con.execute("BEGIN")
        try:
            yield self.con
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        else:
            self.con.execute("COMMIT")

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> sqlite3.Cursor:
        return self.con.execute(sql, params)

    def query_df(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> pd.DataFrame:
        cur = self.con.execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)

    def table_exists(self, name: str) -> bool:
        row = self.con.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name = ?", (name,)
        ).fetchone()
        return row is not None

    def row_count(self, table: str) -> int:
        if not self.table_exists(table):
            return 0
        return int(self.con.execute(f"SELECT COUNT(*) FROM {q(table)}").fetchone()[0])

    def insert_frame(self, table: str, df: pd.DataFrame, dtypes: dict[str, str]) -> int:
        """Insert rows converting values by declared dtype (default text)."""
        if df.empty:
            return 0
        cols = list(df.columns)
        kinds = [dtypes.get(c, "integer" if c == "_source_row" else VARCHAR) for c in cols]
        placeholders = ", ".join("?" for _ in cols)
        sql = f"INSERT INTO {q(table)} ({', '.join(q(c) for c in cols)}) VALUES ({placeholders})"
        rows = (
            tuple(_py_value(v, k) for v, k in zip(record, kinds))
            for record in df.itertuples(index=False, name=None)
        )
        self.con.executemany(sql, rows)
        return len(df)

    # Catalog -------------------------------------------------------------
    def get_dataset(self, name: str) -> dict[str, Any] | None:
        row = self.con.execute(
            "SELECT name, signature, source_columns_json, columns_json, rule FROM datasets WHERE name = ?", (name,)
        ).fetchone()
        if not row:
            return None
        return {
            "name": row[0],
            "signature": row[1],
            "source_columns": json.loads(row[2]),
            "columns": json.loads(row[3]),  # list of [name, dtype, date_format]
            "rule": row[4],
        }

    def find_dataset_by_signature(self, signature: str) -> str | None:
        row = self.con.execute(
            "SELECT name FROM datasets WHERE signature = ? AND rule IS NULL ORDER BY created_at LIMIT 1", (signature,)
        ).fetchone()
        return row[0] if row else None

    def list_datasets(self) -> list[str]:
        return [r[0] for r in self.con.execute("SELECT name FROM datasets ORDER BY name").fetchall()]

    def create_dataset(
        self,
        name: str,
        signature: str,
        source_columns: list[str],
        columns: list[tuple[str, str, str | None]],
        rule: str | None,
        unique_key: list[str] | None = None,
    ) -> None:
        """Create catalog entry plus bronze/silver/quarantine tables and gold view."""
        self.con.execute(
            "INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?)",
            (name, signature, json.dumps(source_columns), json.dumps([list(c) for c in columns]), rule, utc_now()),
        )
        lineage = '"_file_id" TEXT NOT NULL, "_source_row" INTEGER NOT NULL, "_ingested_at" TEXT NOT NULL'
        bronze_cols = ", ".join(f"{q(c)} TEXT" for c in source_columns)
        silver_cols = ", ".join(f"{q(c[0])} {SQL_TYPES[c[1]]}" for c in columns)
        self.con.execute(f"CREATE TABLE {q(table_name('bronze', name))} ({bronze_cols}, {lineage})")
        self.con.execute(f"CREATE TABLE {q(table_name('silver', name))} ({silver_cols}, {lineage})")
        self.con.execute(
            f"CREATE TABLE {q(table_name('quarantine', name))} ({bronze_cols}, {lineage}, \"_reasons\" TEXT NOT NULL)"
        )
        self.create_gold_view(name, [c[0] for c in columns], unique_key)

    def create_gold_view(self, name: str, columns: list[str], unique_key: list[str] | None) -> None:
        """Gold = validated records + a duplicate flag (first occurrence is kept unflagged)."""
        key = [c for c in (unique_key or []) if c in columns] or columns
        partition = ", ".join(q(c) for c in key)
        silver = q(table_name("silver", name))
        view = q(table_name("gold", name))
        self.con.execute(f"DROP VIEW IF EXISTS {view}")
        self.con.execute(
            f"CREATE VIEW {view} AS SELECT *, "
            f"(ROW_NUMBER() OVER (PARTITION BY {partition} ORDER BY \"_file_id\", \"_source_row\") > 1)"
            f" AS \"_is_duplicate\" FROM {silver}"
        )

    def load_layer(
        self,
        layer: str,
        dataset: str,
        columns: list[str] | None = None,
        limit: int | None = None,
        where: str | None = None,
        params: tuple[Any, ...] = (),
    ) -> pd.DataFrame:
        """Load a layer as a DataFrame with dtypes restored from the catalog.

        ``where`` must use ``?`` placeholders for values (never string-formatted input).
        """
        meta = self.get_dataset(dataset)
        if meta is None:
            raise KeyError(f"Unknown dataset '{dataset}'")
        table = table_name(layer, dataset)
        select = ", ".join(q(c) for c in columns) if columns else "*"
        sql = f"SELECT {select} FROM {q(table)}"
        if where:
            sql += f" WHERE {where}"
        sql += ' ORDER BY "_file_id", "_source_row"'
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        df = self.query_df(sql, params)
        if layer in ("silver", "gold"):
            dtypes = {c[0]: c[1] for c in meta["columns"]}
            for c in df.columns:
                kind = dtypes.get(c)
                if kind == DOUBLE:
                    df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
                elif kind == TIMESTAMP:
                    df[c] = pd.to_datetime(df[c], errors="coerce")
                elif kind == BOOLEAN:
                    df[c] = df[c].map(lambda v: None if v is None else bool(v)).astype(object)
            if "_is_duplicate" in df.columns:
                df["_is_duplicate"] = df["_is_duplicate"].astype(bool)
        return df

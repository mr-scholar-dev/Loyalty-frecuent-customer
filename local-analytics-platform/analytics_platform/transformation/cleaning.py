"""Cleaning helpers: unit conversion, missing-value summary, duplicate flags.

Nothing here deletes or imputes observations. Duplicates and missing values are
reported and flagged; the analyst decides what to do with them.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from .standardization import DOUBLE, sanitize_identifier


def apply_unit_conversions(
    df: pd.DataFrame, dtypes: dict[str, str], conversions: dict[str, dict[str, Any]]
) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    """Apply ``new = value * factor + offset`` to numeric columns.

    With ``rename`` the converted values go into a NEW column and the original is
    kept, so the conversion is auditable. Returns (frame, new dtypes, log lines).
    """
    out = df.copy()
    new_dtypes = dict(dtypes)
    log: list[str] = []
    for source, spec in conversions.items():
        col = sanitize_identifier(source)
        if col not in out.columns:
            continue
        if new_dtypes.get(col) != DOUBLE:
            log.append(f"unit conversion skipped for '{col}': column is {new_dtypes.get(col)}, not numeric")
            continue
        factor = float(spec["factor"])
        offset = float(spec.get("offset", 0.0))
        target = sanitize_identifier(spec["rename"]) if spec.get("rename") else col
        out[target] = out[col] * factor + offset
        new_dtypes[target] = DOUBLE
        log.append(f"unit conversion {col} -> {target}: value * {factor} + {offset}")
    return out, new_dtypes, log


def missing_value_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per-column count and percentage of missing values (lineage columns excluded)."""
    cols = [c for c in df.columns if not c.startswith("_")]
    total = len(df)
    rows = []
    for c in cols:
        missing = int(df[c].isna().sum())
        rows.append({"column": c, "missing": missing, "missing_pct": (missing / total * 100) if total else 0.0})
    return pd.DataFrame(rows, columns=["column", "missing", "missing_pct"])


def duplicate_mask(df: pd.DataFrame, key: list[str] | None = None) -> pd.Series:
    """True for every row after the first occurrence of its key (or full row)."""
    cols = [c for c in (key or df.columns) if c in df.columns and not c.startswith("_")]
    if not cols:
        return pd.Series(False, index=df.index)
    return df.duplicated(subset=cols, keep="first")

"""Column-name standardisation, missing-value normalisation and type inference.

Every function is pure (input DataFrame/Series in, new object out) so the
transformations are reproducible and independently testable.
"""

from __future__ import annotations

import re
import unicodedata
import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd

DOUBLE, BOOLEAN, TIMESTAMP, VARCHAR = "double", "boolean", "timestamp", "varchar"
DTYPES = (DOUBLE, BOOLEAN, TIMESTAMP, VARCHAR)

_TRUE = {"true", "yes", "y", "t"}
_FALSE = {"false", "no", "n", "f"}
_LEADING_ZERO = re.compile(r"^[+-]?0\d")


def sanitize_identifier(name: str, fallback: str = "column") -> str:
    """Lower-case snake_case identifier made only of [a-z0-9_]."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()
    if not text:
        text = fallback
    if text[0].isdigit():
        text = f"c_{text}"
    return text


def standardize_column_names(columns: list[str]) -> tuple[list[str], dict[str, str]]:
    """Return standardised names (unique) and the original -> standard mapping."""
    result: list[str] = []
    mapping: dict[str, str] = {}
    seen: dict[str, int] = {}
    for i, original in enumerate(columns):
        std = sanitize_identifier(original, fallback=f"column_{i + 1}")
        if std.startswith("_"):
            std = f"col{std}"
        if std in seen:
            seen[std] += 1
            std = f"{std}_{seen[std]}"
        seen.setdefault(std, 1)
        result.append(std)
        mapping[str(original)] = std
    return result, mapping


def normalize_missing(df: pd.DataFrame, null_tokens: list[str], strip: bool = True) -> tuple[pd.DataFrame, int]:
    """Strip whitespace and convert configured null tokens to missing (None).

    Returns the new frame and the number of cells converted to missing.
    """
    tokens = set(null_tokens)
    out = df.copy()
    converted = 0
    for col in out.columns:
        s = out[col]
        if strip:
            s = s.map(lambda v: v.strip() if isinstance(v, str) else v)
        mask = s.map(lambda v: v is not None and isinstance(v, str) and v in tokens).astype(bool)
        converted += int(mask.sum())
        s = s.astype(object).where(s.notna() & ~mask, None)
        out[col] = s
    return out, converted


@dataclass(frozen=True)
class InferredType:
    dtype: str
    date_format: str | None = None
    note: str | None = None


def _non_null(series: pd.Series) -> pd.Series:
    return series[series.map(lambda v: v is not None and not (isinstance(v, float) and np.isnan(v)))].astype(str)


def _parse_dates(values: pd.Series, fmt: str) -> pd.Series:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if fmt == "ISO8601":
            return pd.to_datetime(values, format="ISO8601", errors="coerce")
        return pd.to_datetime(values, format=fmt, errors="coerce")


def infer_type(series: pd.Series, threshold: float, date_formats: list[str]) -> InferredType:
    """Infer a column type from raw string values.

    A type is accepted when at least ``threshold`` of the non-missing values parse.
    Identifier-like values with leading zeros (``"00123"``) stay text so codes are
    not corrupted into numbers.
    """
    values = _non_null(series)
    if values.empty:
        return InferredType(VARCHAR, note="no non-missing values")
    n = len(values)

    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().sum() / n >= threshold:
        if values.map(lambda v: bool(_LEADING_ZERO.match(v)) and "." not in v).any():
            return InferredType(VARCHAR, note="leading zeros kept as text (identifier)")
        return InferredType(DOUBLE)

    lowered = values.str.lower()
    if lowered.isin(_TRUE | _FALSE).sum() / n >= threshold:
        return InferredType(BOOLEAN)

    best: tuple[float, str] | None = None
    matched: list[str] = []
    for fmt in date_formats:
        ratio = _parse_dates(values, fmt).notna().sum() / n
        if ratio >= threshold:
            matched.append(fmt)
            if best is None or ratio > best[0]:
                best = (ratio, fmt)
    if best is not None:
        note = None
        if len([m for m in matched if m != "ISO8601"]) > 1:
            note = f"ambiguous date formats {matched}; using {best[1]} (first best match)"
        return InferredType(TIMESTAMP, date_format=best[1], note=note)

    return InferredType(VARCHAR)


def cast_series(series: pd.Series, dtype: str, date_format: str | None = None) -> tuple[pd.Series, pd.Series]:
    """Cast raw values to ``dtype``.

    Returns ``(typed, invalid_mask)`` where ``invalid_mask`` marks values that were
    present in the source but could not be converted. Callers must quarantine
    those records instead of keeping a silently-nulled value.
    """
    present = series.map(lambda v: v is not None and not (isinstance(v, float) and np.isnan(v))).astype(bool)
    as_str = series.map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))

    if dtype == DOUBLE:
        typed = pd.to_numeric(as_str, errors="coerce").astype("float64")
    elif dtype == BOOLEAN:
        lowered = as_str.map(lambda v: v.lower() if isinstance(v, str) else v)
        typed = lowered.map(lambda v: True if v in _TRUE else (False if v in _FALSE else None)).astype(object)
    elif dtype == TIMESTAMP:
        typed = _parse_dates(as_str, date_format or "ISO8601")
    elif dtype == VARCHAR:
        typed = as_str.astype(object)
    else:  # pragma: no cover - guarded by DTYPES
        raise ValueError(f"Unknown dtype {dtype}")

    invalid = present & typed.isna()
    return typed, invalid.astype(bool)

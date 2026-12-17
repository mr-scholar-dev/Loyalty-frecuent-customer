"""Record-level data-quality checks.

Each check returns a list of :class:`Issue`. Issues with ``severity='critical'``
cause the record to be QUARANTINED (kept, with the reason, in a separate table);
``warning`` issues are recorded and the record stays in the silver layer.
"""

from __future__ import annotations

import operator
import re
from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from ..transformation.standardization import sanitize_identifier

CRITICAL, WARNING = "critical", "warning"

# Category names follow the project plan (Module 3).
COMPLETENESS, UNIQUENESS, VALIDITY, CONSISTENCY, ACCURACY, INTEGRITY, TIMELINESS = (
    "completeness",
    "uniqueness",
    "validity",
    "consistency",
    "accuracy",
    "integrity",
    "timeliness",
)


@dataclass(frozen=True)
class Issue:
    source_row: int | None
    column: str | None
    check: str
    category: str
    severity: str
    message: str
    value: str | None = None


def _fmt(v: Any) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    return str(v)


def check_type_validity(raw: pd.DataFrame, invalid_masks: dict[str, pd.Series], dtypes: dict[str, str]) -> list[Issue]:
    issues: list[Issue] = []
    for col, mask in invalid_masks.items():
        for idx in mask[mask].index:
            issues.append(
                Issue(
                    int(raw.at[idx, "_source_row"]),
                    col,
                    "type",
                    VALIDITY,
                    CRITICAL,
                    f"value cannot be read as {dtypes[col]}",
                    _fmt(raw.at[idx, col]),
                )
            )
    return issues


def check_required(df: pd.DataFrame, required: tuple[str, ...]) -> list[Issue]:
    issues: list[Issue] = []
    for name in required:
        col = sanitize_identifier(name)
        if col not in df.columns:
            continue  # schema validation reports missing columns
        for idx in df.index[df[col].isna()]:
            issues.append(
                Issue(int(df.at[idx, "_source_row"]), col, "required", COMPLETENESS, CRITICAL, "required value is missing")
            )
    return issues


def check_ranges(df: pd.DataFrame, ranges: dict[str, dict[str, Any]]) -> list[Issue]:
    issues: list[Issue] = []
    for name, spec in ranges.items():
        col = sanitize_identifier(name)
        if col not in df.columns or not pd.api.types.is_numeric_dtype(df[col]):
            continue
        lo, hi = spec.get("min"), spec.get("max")
        severity = spec.get("severity", WARNING)
        s = df[col]
        bad = pd.Series(False, index=df.index)
        if lo is not None:
            bad |= s < float(lo)
        if hi is not None:
            bad |= s > float(hi)
        for idx in df.index[bad.fillna(False).astype(bool)]:
            issues.append(
                Issue(
                    int(df.at[idx, "_source_row"]),
                    col,
                    "range",
                    ACCURACY,
                    severity,
                    f"outside acceptable range [{lo}, {hi}]",
                    _fmt(s.at[idx]),
                )
            )
    return issues


def check_allowed_values(df: pd.DataFrame, allowed: dict[str, tuple[Any, ...]]) -> list[Issue]:
    issues: list[Issue] = []
    for name, values in allowed.items():
        col = sanitize_identifier(name)
        if col not in df.columns:
            continue
        accepted = {str(v) for v in values}
        s = df[col]
        bad = s.notna() & ~s.map(lambda v: str(v) in accepted).astype(bool)
        for idx in df.index[bad]:
            issues.append(
                Issue(int(df.at[idx, "_source_row"]), col, "allowed_values", VALIDITY, CRITICAL,
                      f"value not in allowed list {sorted(accepted)}", _fmt(s.at[idx]))
            )
    return issues


_OPS: dict[str, Callable[[Any, Any], Any]] = {
    "<=": operator.le,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
}
_EXPR = re.compile(r"^\s*([A-Za-z_][\w ]*?)\s*(<=|>=|==|!=|<|>)\s*([A-Za-z_][\w ]*?|-?\d+(?:\.\d+)?)\s*$")


def parse_consistency_rule(expr: str) -> tuple[str, str, str | float]:
    m = _EXPR.match(expr)
    if not m:
        raise ValueError(f"Invalid consistency rule '{expr}'. Use 'column_a <= column_b' or 'column <= 10'.")
    left, op, right = m.groups()
    try:
        right_val: str | float = float(right)
    except ValueError:
        right_val = sanitize_identifier(right)
    return sanitize_identifier(left), op, right_val


def check_consistency(df: pd.DataFrame, rules: tuple[str, ...]) -> list[Issue]:
    issues: list[Issue] = []
    for expr in rules:
        left, op, right = parse_consistency_rule(expr)
        if left not in df.columns or (isinstance(right, str) and right not in df.columns):
            continue
        lhs = df[left]
        rhs = df[right] if isinstance(right, str) else right
        both = lhs.notna() & (rhs.notna() if isinstance(rhs, pd.Series) else True)
        ok = _OPS[op](lhs, rhs)
        bad = both & ~ok.fillna(False).astype(bool)
        for idx in df.index[bad]:
            issues.append(
                Issue(int(df.at[idx, "_source_row"]), left, "consistency", CONSISTENCY, CRITICAL,
                      f"rule violated: {expr}", _fmt(lhs.at[idx]))
            )
    return issues


def check_duplicates(df: pd.DataFrame, key: tuple[str, ...]) -> list[Issue]:
    """Flag (not remove) duplicates inside one file. Cross-file duplicates are
    flagged in the gold layer (``_is_duplicate``)."""
    cols = [sanitize_identifier(k) for k in key] if key else [c for c in df.columns if not c.startswith("_")]
    cols = [c for c in cols if c in df.columns]
    if not cols:
        return []
    dup = df.duplicated(subset=cols, keep="first")
    label = "key " + ", ".join(cols) if key else "all columns"
    return [
        Issue(int(df.at[idx, "_source_row"]), None, "duplicate", UNIQUENESS, WARNING, f"duplicate record ({label})")
        for idx in df.index[dup]
    ]

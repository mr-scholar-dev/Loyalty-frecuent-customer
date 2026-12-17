"""Outlier detection (plan §4.6, initial methods).

Outliers are FLAGGED for investigation and never removed from the data.
Advanced methods (Isolation Forest, LOF) are a later phase.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

METHODS = ("iqr", "modified_z", "threshold")


def iqr_flags(series: pd.Series, k: float = 1.5) -> tuple[pd.Series, pd.Series]:
    """Tukey fences: below Q1 - k*IQR or above Q3 + k*IQR. Returns (flag, distance-in-IQRs)."""
    x = pd.to_numeric(series, errors="coerce")
    q1, q3 = x.quantile(0.25), x.quantile(0.75)
    iqr = q3 - q1
    lo, hi = q1 - k * iqr, q3 + k * iqr
    flag = ((x < lo) | (x > hi)).fillna(False)
    score = pd.Series(np.where(x < lo, (lo - x) / iqr if iqr else np.inf,
                               np.where(x > hi, (x - hi) / iqr if iqr else np.inf, 0.0)), index=x.index)
    return flag.astype(bool), score.where(x.notna())


def modified_z_scores(series: pd.Series) -> pd.Series:
    """Iglewicz & Hoaglin modified z = 0.6745 * (x - median) / MAD.

    When MAD = 0 (more than half the values identical) the mean absolute
    deviation scaled by 1.253314 is used instead (IBM SPSS convention), so the
    score stays defined.
    """
    x = pd.to_numeric(series, errors="coerce")
    med = x.median()
    mad = (x - med).abs().median()
    if mad and np.isfinite(mad):
        return 0.6745 * (x - med) / mad
    meanad = (x - med).abs().mean()
    if not meanad or not np.isfinite(meanad):
        return pd.Series(0.0, index=x.index).where(x.notna())
    return (x - med) / (1.253314 * meanad)


def modified_z_flags(series: pd.Series, threshold: float = 3.5) -> tuple[pd.Series, pd.Series]:
    z = modified_z_scores(series)
    return (z.abs() > threshold).fillna(False).astype(bool), z


def threshold_flags(series: pd.Series, minimum: float | None = None, maximum: float | None = None) -> tuple[pd.Series, pd.Series]:
    x = pd.to_numeric(series, errors="coerce")
    flag = pd.Series(False, index=x.index)
    if minimum is not None:
        flag |= x < minimum
    if maximum is not None:
        flag |= x > maximum
    return flag.fillna(False).astype(bool), x


def outlier_report(
    df: pd.DataFrame,
    column: str,
    method: str = "iqr",
    *,
    k: float = 1.5,
    z_threshold: float = 3.5,
    minimum: float | None = None,
    maximum: float | None = None,
    id_columns: list[str] | None = None,
) -> pd.DataFrame:
    """Flagged rows with their score; the source DataFrame is not modified."""
    if method == "iqr":
        flag, score = iqr_flags(df[column], k)
    elif method == "modified_z":
        flag, score = modified_z_flags(df[column], z_threshold)
    elif method == "threshold":
        flag, score = threshold_flags(df[column], minimum, maximum)
    else:
        raise ValueError(f"method must be one of {METHODS}")
    keep = [c for c in (id_columns or []) if c in df.columns and c != column]
    lineage = [c for c in ("_file_id", "_source_row") if c in df.columns]
    out = df.loc[flag, keep + [column] + lineage].copy()
    out["score"] = score[flag]
    out["method"] = method
    return out

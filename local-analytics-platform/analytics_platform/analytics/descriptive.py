"""Descriptive statistics (plan §4.1).

Conventions (documented so results can be verified independently):
* standard deviation and variance use the sample formula (ddof = 1);
* quantiles use linear interpolation (NumPy/pandas default, Excel PERCENTILE.INC);
* skewness is the adjusted Fisher-Pearson coefficient (Excel SKEW);
* kurtosis is EXCESS kurtosis, bias-corrected (Excel KURT; normal = 0);
* coefficient of variation = sd / mean, reported only when the mean is > 0
  (CV is meaningful for ratio-scale, positive data).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


def _pct_label(p: float) -> str:
    return f"p{round(p * 100, 2):g}"


def numeric_columns(df: pd.DataFrame) -> list[str]:
    return [
        c for c in df.columns
        if not str(c).startswith("_") and pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
    ]


def categorical_columns(df: pd.DataFrame) -> list[str]:
    num = set(numeric_columns(df))
    return [c for c in df.columns if not str(c).startswith("_") and c not in num
            and not pd.api.types.is_datetime64_any_dtype(df[c])]


def describe_series(series: pd.Series, percentiles: list[float] | None = None) -> dict[str, float]:
    pcts = percentiles if percentiles is not None else [0.05, 0.25, 0.5, 0.75, 0.95]
    total = int(len(series))
    x = pd.to_numeric(series, errors="coerce").dropna().to_numpy(dtype="float64")
    n = int(x.size)
    out: dict[str, float] = {
        "n": float(n),
        "missing": float(total - n),
        "missing_pct": float((total - n) / total * 100) if total else float("nan"),
    }
    nan = float("nan")
    if n == 0:
        for k in ("mean", "median", "std", "variance", "min", "max", "q1", "q3", "iqr", "cv", "skewness", "kurtosis"):
            out[k] = nan
        for p in pcts:
            out[_pct_label(p)] = nan
        return out
    mean = float(np.mean(x))
    std = float(np.std(x, ddof=1)) if n > 1 else nan
    q1, q3 = (float(v) for v in np.quantile(x, [0.25, 0.75]))
    out.update(
        mean=mean,
        median=float(np.median(x)),
        std=std,
        variance=std**2 if n > 1 else nan,
        min=float(np.min(x)),
        max=float(np.max(x)),
        q1=q1,
        q3=q3,
        iqr=q3 - q1,
        cv=(std / mean) if (n > 1 and mean > 0) else nan,
        skewness=float(stats.skew(x, bias=False)) if n >= 3 and np.ptp(x) > 0 else nan,
        kurtosis=float(stats.kurtosis(x, fisher=True, bias=False)) if n >= 4 and np.ptp(x) > 0 else nan,
    )
    for p in pcts:
        out[_pct_label(p)] = float(np.quantile(x, p))
    return out


def describe(df: pd.DataFrame, columns: list[str] | None = None, percentiles: list[float] | None = None) -> pd.DataFrame:
    """One row per numeric column with every statistic in plan §4.1."""
    cols = columns or numeric_columns(df)
    rows = [{"variable": c, **describe_series(df[c], percentiles)} for c in cols]
    return pd.DataFrame(rows).set_index("variable") if rows else pd.DataFrame()


def describe_categorical(df: pd.DataFrame, columns: list[str] | None = None) -> pd.DataFrame:
    cols = columns or categorical_columns(df)
    rows = []
    total = len(df)
    for c in cols:
        s = df[c]
        non_null = s.dropna()
        counts = non_null.astype(str).value_counts()
        rows.append({
            "variable": c,
            "n": int(non_null.size),
            "missing": int(total - non_null.size),
            "missing_pct": (total - non_null.size) / total * 100 if total else float("nan"),
            "unique": int(counts.size),
            "top": counts.index[0] if counts.size else None,
            "top_freq": int(counts.iloc[0]) if counts.size else 0,
        })
    return pd.DataFrame(rows).set_index("variable") if rows else pd.DataFrame()

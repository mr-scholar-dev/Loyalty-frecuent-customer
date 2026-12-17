"""Correlation analysis (plan §4.3) with confidence intervals and method notes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

METHODS = ("pearson", "spearman", "kendall")

METHOD_NOTES = {
    "pearson": (
        "Pearson r measures LINEAR association. Assumes roughly linear relationship, no extreme "
        "outliers, and (for the p-value/CI) approximately bivariate-normal data. Sensitive to outliers."
    ),
    "spearman": (
        "Spearman rho measures MONOTONIC association using ranks. Robust to outliers and non-linear "
        "monotonic trends. Many ties (e.g. zero-heavy data) reduce its reliability."
    ),
    "kendall": (
        "Kendall tau measures monotonic association from concordant/discordant pairs. Handles ties "
        "(tau-b) and small samples well; values are typically smaller in magnitude than Spearman's."
    ),
}

# Fisher-z standard errors: Pearson 1/sqrt(n-3); Spearman sqrt(1.06/(n-3)) and
# Kendall sqrt(0.437/(n-4)) after Fieller, Hartley & Pearson (1957).
_SE = {
    "pearson": lambda n: 1 / math.sqrt(n - 3),
    "spearman": lambda n: math.sqrt(1.06 / (n - 3)),
    "kendall": lambda n: math.sqrt(0.437 / (n - 4)),
}
_MIN_N = {"pearson": 4, "spearman": 4, "kendall": 5}


@dataclass(frozen=True)
class CorrelationResult:
    x: str
    y: str
    method: str
    n: int
    coefficient: float
    p_value: float
    ci_low: float
    ci_high: float


def _check_method(method: str) -> None:
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")


def fisher_ci(r: float, n: int, method: str, confidence: float = 0.95) -> tuple[float, float]:
    if n < _MIN_N[method] or not np.isfinite(r):
        return float("nan"), float("nan")
    r = max(min(r, 0.999999), -0.999999)
    z = math.atanh(r)
    crit = float(stats.norm.ppf(0.5 + confidence / 2))
    se = _SE[method](n)
    return math.tanh(z - crit * se), math.tanh(z + crit * se)


def correlate(df: pd.DataFrame, x: str, y: str, method: str = "pearson", confidence: float = 0.95) -> CorrelationResult:
    """Correlation of two variables on complete (pairwise non-missing) cases."""
    _check_method(method)
    pair = df[[x, y]].apply(pd.to_numeric, errors="coerce").dropna()
    n = len(pair)
    nan = float("nan")
    if n < 3 or pair[x].nunique() < 2 or pair[y].nunique() < 2:
        return CorrelationResult(x, y, method, n, nan, nan, nan, nan)
    a, b = pair[x].to_numpy(), pair[y].to_numpy()
    if method == "pearson":
        res = stats.pearsonr(a, b)
    elif method == "spearman":
        res = stats.spearmanr(a, b)
    else:
        res = stats.kendalltau(a, b)
    r, p = float(res[0]), float(res[1])
    lo, hi = fisher_ci(r, n, method, confidence)
    return CorrelationResult(x, y, method, n, r, p, lo, hi)


def correlation_matrix(df: pd.DataFrame, columns: list[str], method: str = "pearson") -> pd.DataFrame:
    _check_method(method)
    data = df[columns].apply(pd.to_numeric, errors="coerce")
    return data.corr(method=method)


def correlation_table(df: pd.DataFrame, columns: list[str], method: str = "pearson",
                      confidence: float = 0.95) -> pd.DataFrame:
    """All variable pairs with coefficient, p-value, n and confidence interval."""
    rows = [correlate(df, a, b, method, confidence).__dict__ for a, b in combinations(columns, 2)]
    return pd.DataFrame(rows, columns=["x", "y", "method", "n", "coefficient", "p_value", "ci_low", "ci_high"])

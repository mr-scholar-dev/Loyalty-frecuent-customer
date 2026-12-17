"""Distribution analysis (plan §4.2).

Normality tests are reported together with shape statistics and a Q-Q plot.
The platform never decides "parametric vs non-parametric" from a p-value alone:
large samples flag trivial departures, small samples miss real ones.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

SHAPIRO_MAX_N = 5000


@dataclass(frozen=True)
class NormalityResult:
    n: int
    shapiro_w: float | None
    shapiro_p: float | None
    anderson_stat: float | None
    anderson_crit_5pct: float | None
    skewness: float
    excess_kurtosis: float
    notes: tuple[str, ...]

    def as_frame(self) -> pd.DataFrame:
        rows = [
            ("n", self.n),
            ("Shapiro-Wilk W", self.shapiro_w),
            ("Shapiro-Wilk p-value", self.shapiro_p),
            ("Anderson-Darling A²", self.anderson_stat),
            ("A-D critical value (5%)", self.anderson_crit_5pct),
            ("Skewness", self.skewness),
            ("Excess kurtosis", self.excess_kurtosis),
        ]
        return pd.DataFrame(rows, columns=["statistic", "value"]).set_index("statistic")


def _clean(series: pd.Series) -> np.ndarray:
    return pd.to_numeric(series, errors="coerce").dropna().to_numpy(dtype="float64")


def normality(series: pd.Series) -> NormalityResult:
    x = _clean(series)
    n = int(x.size)
    notes: list[str] = []
    nan = float("nan")
    if n < 3 or np.ptp(x) == 0:
        return NormalityResult(n, None, None, None, None, nan, nan,
                               ("Too few distinct values for distribution tests.",))

    sw_w = sw_p = None
    if n <= SHAPIRO_MAX_N:
        w, p = stats.shapiro(x)
        sw_w, sw_p = float(w), float(p)
    else:
        notes.append(f"Shapiro-Wilk not computed for n > {SHAPIRO_MAX_N}; rely on Anderson-Darling and the Q-Q plot.")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # newer SciPy warns about a future API change
        ad = stats.anderson(x, dist="norm")
    levels = [float(v) for v in np.atleast_1d(ad.significance_level)]
    crits = [float(v) for v in np.atleast_1d(ad.critical_values)]
    crit5 = crits[levels.index(5.0)] if 5.0 in levels else None

    skew = float(stats.skew(x, bias=False))
    kurt = float(stats.kurtosis(x, fisher=True, bias=False))

    if n >= 1000:
        notes.append("Large sample: tests detect even negligible departures from normality. "
                     "Judge practical impact from the Q-Q plot, skewness and kurtosis.")
    elif n < 30:
        notes.append("Small sample: normality tests have low power; a non-significant result "
                     "does not show the data are normal.")
    if abs(skew) > 1:
        notes.append("Marked skewness (|skew| > 1): consider a transformation, robust or rank-based methods.")
    notes.append("A normality p-value alone should not decide between parametric and non-parametric methods.")
    return NormalityResult(n, sw_w, sw_p, float(ad.statistic), crit5, skew, kurt, tuple(notes))


def histogram_data(series: pd.Series, bins: int = 30) -> tuple[np.ndarray, np.ndarray]:
    """Counts and bin edges computed once (charts never receive raw rows)."""
    x = _clean(series)
    if x.size == 0:
        return np.array([]), np.array([])
    counts, edges = np.histogram(x, bins=bins)
    return counts, edges


def qq_data(series: pd.Series, max_points: int = 5000, seed: int = 0) -> dict[str, np.ndarray | float]:
    """Theoretical vs ordered sample quantiles plus the fitted reference line.

    Large samples are reduced to evenly spaced order statistics, which preserves
    the shape of the plot (deterministic, no random sampling).
    """
    x = np.sort(_clean(series))
    if x.size < 3:
        return {"theoretical": np.array([]), "sample": np.array([]), "slope": float("nan"), "intercept": float("nan")}
    (theoretical, ordered), (slope, intercept, _r) = stats.probplot(x, dist="norm")
    if ordered.size > max_points:
        idx = np.linspace(0, ordered.size - 1, max_points).astype(int)
        theoretical, ordered = theoretical[idx], ordered[idx]
    return {"theoretical": theoretical, "sample": ordered, "slope": float(slope), "intercept": float(intercept)}


def box_stats(series: pd.Series, k: float = 1.5) -> dict[str, float]:
    x = _clean(series)
    if x.size == 0:
        return {}
    q1, med, q3 = (float(v) for v in np.quantile(x, [0.25, 0.5, 0.75]))
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - k * iqr, q3 + k * iqr
    inside = x[(x >= lo_fence) & (x <= hi_fence)]
    return {
        "q1": q1, "median": med, "q3": q3,
        "lowerfence": float(inside.min()) if inside.size else q1,
        "upperfence": float(inside.max()) if inside.size else q3,
        "mean": float(x.mean()),
    }

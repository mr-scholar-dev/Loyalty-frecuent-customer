"""Statistical results checked against independently computed reference values.

Reference values come from closed-form formulas computed here with plain NumPy,
or from well-known published values (noted inline), not from the code under test.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from analytics_platform.analytics import anomaly_detection, correlations, descriptive, distributions

DATA = pd.Series([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0], name="x")


def test_descriptive_matches_formulas():
    d = descriptive.describe_series(DATA)
    x = DATA.to_numpy()
    n = x.size
    mean = x.sum() / n
    var = ((x - mean) ** 2).sum() / (n - 1)
    assert d["mean"] == pytest.approx(5.0)
    assert d["median"] == pytest.approx(4.5)
    assert d["variance"] == pytest.approx(var) and d["variance"] == pytest.approx(32 / 7)
    assert d["std"] == pytest.approx(math.sqrt(32 / 7))
    assert d["min"] == 2.0 and d["max"] == 9.0
    # linear-interpolation quartiles (Excel PERCENTILE.INC): 4.0 and 5.5
    assert d["q1"] == pytest.approx(4.0) and d["q3"] == pytest.approx(5.5)
    assert d["iqr"] == pytest.approx(1.5)
    assert d["cv"] == pytest.approx(math.sqrt(32 / 7) / 5)
    # adjusted Fisher-Pearson skewness (Excel SKEW): n/((n-1)(n-2)) * sum(((x-mean)/s)^3)
    s = math.sqrt(var)
    skew = n / ((n - 1) * (n - 2)) * (((x - mean) / s) ** 3).sum()
    assert d["skewness"] == pytest.approx(skew)
    # Excel KURT formula (bias-corrected excess kurtosis)
    kurt = (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3))) * (((x - mean) / s) ** 4).sum() \
        - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3))
    assert d["kurtosis"] == pytest.approx(kurt)
    assert d["n"] == 8 and d["missing"] == 0


def test_missing_values_are_counted_not_used():
    s = pd.Series([1.0, None, 3.0, None])
    d = descriptive.describe_series(s)
    assert d["n"] == 2 and d["missing"] == 2 and d["missing_pct"] == 50.0
    assert d["mean"] == 2.0


def test_cv_not_reported_for_non_positive_mean():
    assert math.isnan(descriptive.describe_series(pd.Series([-1.0, 1.0, -2.0]))["cv"])


def test_pearson_and_ci_match_closed_form():
    rng = np.random.default_rng(1)
    x = rng.normal(size=50)
    y = 0.6 * x + rng.normal(size=50)
    df = pd.DataFrame({"x": x, "y": y})
    res = correlations.correlate(df, "x", "y", "pearson")
    r = np.corrcoef(x, y)[0, 1]
    assert res.coefficient == pytest.approx(r)
    z, se = math.atanh(r), 1 / math.sqrt(50 - 3)
    assert res.ci_low == pytest.approx(math.tanh(z - 1.959964 * se), abs=1e-6)
    assert res.ci_high == pytest.approx(math.tanh(z + 1.959964 * se), abs=1e-6)
    # t-test p-value for r
    t = r * math.sqrt(48 / (1 - r**2))
    from scipy import stats
    assert res.p_value == pytest.approx(2 * stats.t.sf(abs(t), 48))


def test_spearman_equals_pearson_on_ranks():
    df = pd.DataFrame({"a": [1, 2, 3, 4, 5, 6], "b": [1, 4, 9, 16, 25, 36.0]})
    res = correlations.correlate(df, "a", "b", "spearman")
    assert res.coefficient == pytest.approx(1.0)
    df2 = pd.DataFrame({"a": [3.0, 1, 4, 1, 5, 9, 2, 6], "b": [2.0, 7, 1, 8, 2, 8, 1, 8]})
    ranks = df2.rank()
    assert correlations.correlate(df2, "a", "b", "spearman").coefficient == pytest.approx(
        np.corrcoef(ranks["a"], ranks["b"])[0, 1])


def test_kendall_tau_b_matches_pair_count():
    a = [1.0, 2, 3, 4, 5]
    b = [3.0, 1, 2, 5, 4]
    conc = disc = 0
    for i in range(5):
        for j in range(i + 1, 5):
            sgn = (a[i] - a[j]) * (b[i] - b[j])
            conc += sgn > 0
            disc += sgn < 0
    expected = (conc - disc) / 10  # no ties -> tau-a == tau-b
    res = correlations.correlate(pd.DataFrame({"a": a, "b": b}), "a", "b", "kendall")
    assert res.coefficient == pytest.approx(expected)


def test_correlation_uses_pairwise_complete_cases():
    df = pd.DataFrame({"a": [1.0, 2, 3, None, 5], "b": [2.0, 4, 6, 8, None]})
    res = correlations.correlate(df, "a", "b")
    assert res.n == 3 and res.coefficient == pytest.approx(1.0)


def test_shapiro_reference_value():
    # Values from SciPy's own documented example are avoided; instead verify
    # behaviour: a strongly skewed sample is detected, a normal one is not.
    rng = np.random.default_rng(3)
    normal = distributions.normality(pd.Series(rng.normal(size=200)))
    skewed = distributions.normality(pd.Series(rng.exponential(size=200)))
    assert normal.shapiro_p is not None and normal.shapiro_p > 0.01
    assert skewed.shapiro_p is not None and skewed.shapiro_p < 0.001
    assert skewed.anderson_stat > skewed.anderson_crit_5pct
    assert any("p-value alone" in n for n in normal.notes)


def test_large_sample_skips_shapiro_with_note():
    res = distributions.normality(pd.Series(np.random.default_rng(0).normal(size=6000)))
    assert res.shapiro_p is None and res.anderson_stat is not None
    assert any("not computed" in n for n in res.notes)


def test_iqr_outliers_flag_without_removing():
    s = pd.Series([10.0, 11, 12, 11, 10, 12, 11, 50])
    before = s.copy()
    flag, score = anomaly_detection.iqr_flags(s)
    assert flag.tolist() == [False] * 7 + [True]
    pd.testing.assert_series_equal(s, before)
    q1, q3 = np.quantile(s, [0.25, 0.75])
    assert score.iloc[-1] == pytest.approx((50 - (q3 + 1.5 * (q3 - q1))) / (q3 - q1))


def test_modified_z_matches_definition():
    s = pd.Series([1.0, 2, 3, 4, 100])
    z = anomaly_detection.modified_z_scores(s)
    med, mad = 3.0, 1.0  # |x - 3| = [2,1,0,1,97] -> median 1
    assert z.iloc[-1] == pytest.approx(0.6745 * (100 - med) / mad)
    flag, _ = anomaly_detection.modified_z_flags(s, 3.5)
    assert flag.tolist() == [False, False, False, False, True]


def test_outlier_report_keeps_lineage():
    df = pd.DataFrame({"v": [1.0, 1.1, 0.9, 1.0, 9.0], "_file_id": ["f"] * 5, "_source_row": range(1, 6)})
    rep = anomaly_detection.outlier_report(df, "v", "threshold", maximum=5)
    assert rep["_source_row"].tolist() == [5]


def test_qq_and_histogram_data():
    s = pd.Series(np.arange(100, dtype=float))
    counts, edges = distributions.histogram_data(s, 10)
    assert counts.sum() == 100 and len(edges) == 11
    qq = distributions.qq_data(s, max_points=20)
    assert len(qq["sample"]) == 20 and qq["slope"] > 0

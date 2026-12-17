"""Charts (matplotlib default, plotly optional), record filters and EDA mode."""

from __future__ import annotations

import pandas as pd
import pytest

from analytics_platform import explore_file, filter_records, load_for_exploration
from analytics_platform.app import charts

BACKENDS = ["matplotlib"] + (["plotly"] if charts.plotly_available() else [])


@pytest.fixture(params=BACKENDS)
def backend(request, monkeypatch):
    monkeypatch.setattr(charts, "BACKEND", request.param)
    return request.param


def test_charts_build(backend):
    s = pd.Series(range(50), dtype=float, name="v")
    df = pd.DataFrame({"v": s, "g": ["a", "b"] * 25, "w": s * 2})
    trend = pd.DataFrame({"file_name": ["a.csv", "b.csv"], "rows_loaded": [5, 7], "rows_quarantined": [1, 0]})
    missing = pd.DataFrame({"column": ["v", "w"], "missing_pct": [0.0, 10.0]})
    figs = [charts.histogram(s), charts.box_plot(df, "v", "g"), charts.qq_plot(s),
            charts.scatter(df, "v", "w", max_points=10), charts.correlation_heatmap(df[["v", "w"]].corr(), "pearson"),
            charts.quality_trend(trend), charts.missing_bar(missing)]
    for fig in figs:
        if backend == "matplotlib":
            png = charts.to_png(fig)
            assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 2000
        else:
            assert fig.to_dict()["data"]


def test_show_matplotlib_displays_png(monkeypatch):
    shown = []
    import IPython.display as ipd
    monkeypatch.setattr(ipd, "display", lambda obj: shown.append(obj))
    monkeypatch.setattr(charts, "BACKEND", "matplotlib")
    charts.show(charts.histogram(pd.Series([1.0, 2.0, 2.0], name="v")))
    assert isinstance(shown[0], ipd.Image)


def test_auto_backend_without_plotly(monkeypatch):
    monkeypatch.setattr(charts, "BACKEND", "auto")
    monkeypatch.setattr(charts, "plotly_available", lambda: False)
    assert charts.active_backend() == "matplotlib"


def test_iframe_chart_html_is_self_contained(monkeypatch):
    pytest.importorskip("plotly")
    monkeypatch.setattr(charts, "BACKEND", "plotly")
    html_out = charts.to_iframe_html(charts.histogram(pd.Series([1.0, 2.0, 2.0, 3.0], name="v")))
    assert html_out.startswith("<iframe srcdoc=") and "cdn.plot.ly" in html_out and "<script" not in html_out


def test_filter_records_types():
    df = pd.DataFrame({"n": [1.0, 5.0, None], "t": pd.to_datetime(["2026-01-01", "2026-02-01", None]),
                       "s": ["ab", "cd", None]})
    assert len(filter_records(df, "n", ">", "2")) == 1
    assert len(filter_records(df, "t", ">=", "2026-01-15")) == 1
    assert len(filter_records(df, "s", "contains", "B")) == 1
    assert len(filter_records(df, "n", "is missing", "")) == 1


def test_eda_does_not_touch_pipeline(make_platform, tmp_path):
    ap = make_platform(datasets=[])
    rows = "".join(f"{i},x\n" for i in range(30)) + "bad,z\n"
    df, notes = load_for_exploration(("a,b\n" + rows).encode(), "upload.csv", ap.settings)
    assert notes["a"].startswith("double") and "1 unreadable" in notes["a"]
    assert len(df) == 31 and df["a"].isna().sum() == 1
    f = tmp_path / "eda.csv"
    f.write_text("a,b\n" + rows)
    df2, _ = explore_file(f, ap.settings)
    pd.testing.assert_frame_equal(df, df2)
    assert ap.datasets() == []
    with pytest.raises(FileNotFoundError, match="file browser"):
        explore_file(tmp_path / "missing.csv", ap.settings)

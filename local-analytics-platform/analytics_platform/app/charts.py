"""Charts built from pre-aggregated data (bin counts, quartiles, sampled points).

Backends
--------
* ``matplotlib`` (default): bundled with JupyterLite/Pyodide and Anaconda, so it
  works with NOTHING installed. Figures are rendered to PNG and displayed, which
  needs no notebook extension.
* ``plotly`` (optional, interactive): used only if ``plotly`` is already
  installed and ``BACKEND`` is set to ``"plotly"`` or ``"auto"``.

Set ``charts.BACKEND = "matplotlib" | "plotly" | "auto"``.
"""

from __future__ import annotations

import html
import importlib.util
import io
import sys
from typing import Any

import numpy as np
import pandas as pd

from ..analytics import distributions

BACKEND = "auto"
BLUE, RED, GREEN, ORANGE = "#3b6ea8", "#c0392b", "#27ae60", "#e67e22"


def plotly_available() -> bool:
    return importlib.util.find_spec("plotly") is not None


def active_backend() -> str:
    if BACKEND == "auto":
        return "plotly" if plotly_available() else "matplotlib"
    return BACKEND


# --- matplotlib helpers -------------------------------------------------------
def _mpl_axes(title: str, xlabel: str = "", ylabel: str = "", size: tuple[float, float] = (7.5, 4.0)) -> tuple[Any, Any]:
    from matplotlib.figure import Figure  # object API: no global pyplot state or GUI backend needed

    fig = Figure(figsize=size, dpi=100)
    ax = fig.add_subplot(111)
    ax.set_title(title, fontsize=11, loc="left")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.25)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    return fig, ax


def _plotly_layout(fig: Any, title: str, x: str = "", y: str = "", height: int = 380) -> Any:
    fig.update_layout(title=title, xaxis_title=x, yaxis_title=y, template="plotly_white", height=height,
                      margin=dict(l=50, r=20, t=50, b=45))
    return fig


# --- charts ---------------------------------------------------------------------
def histogram(series: pd.Series, bins: int = 30, title: str | None = None) -> Any:
    counts, edges = distributions.histogram_data(series, bins)
    title = title or f"Histogram — {series.name}"
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure()
        if counts.size:
            fig.add_bar(x=(edges[:-1] + edges[1:]) / 2, y=counts, width=np.diff(edges), marker_color=BLUE)
        return _plotly_layout(fig, title, str(series.name), "Count")
    fig, ax = _mpl_axes(title, str(series.name), "Count")
    if counts.size:
        ax.bar(edges[:-1], counts, width=np.diff(edges), align="edge", color=BLUE, edgecolor="white", linewidth=0.5)
    return fig


def box_plot(df: pd.DataFrame, column: str, group: str | None = None, k: float = 1.5) -> Any:
    groups = [(str(column), df[column])] if not group else [
        (str(g), sub[column]) for g, sub in df.groupby(group, dropna=False)
    ]
    stats = [(name, distributions.box_stats(values, k)) for name, values in groups]
    stats = [(n, b) for n, b in stats if b]
    title = f"Box plot — {column}" + (f" by {group}" if group else "")
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure()
        for name, b in stats:
            fig.add_trace(go.Box(name=name, q1=[b["q1"]], median=[b["median"]], q3=[b["q3"]],
                                 lowerfence=[b["lowerfence"]], upperfence=[b["upperfence"]], mean=[b["mean"]],
                                 boxpoints=False, marker_color=BLUE))
        fig.update_layout(showlegend=False)
        return _plotly_layout(fig, title, "", column)
    fig, ax = _mpl_axes(title, group or "", column)
    if stats:
        ax.bxp([{"label": n, "med": b["median"], "q1": b["q1"], "q3": b["q3"], "whislo": b["lowerfence"],
                 "whishi": b["upperfence"], "mean": b["mean"], "fliers": []} for n, b in stats],
               showmeans=True, showfliers=False, patch_artist=True,
               boxprops={"facecolor": "#dce6f2", "edgecolor": BLUE}, medianprops={"color": BLUE})
    return fig


def qq_plot(series: pd.Series) -> Any:
    d = distributions.qq_data(series)
    title = f"Normal Q-Q plot — {series.name}"
    th = np.asarray(d["theoretical"])
    line_x = np.array([th.min(), th.max()]) if th.size else np.array([])
    line_y = d["slope"] * line_x + d["intercept"] if th.size else np.array([])
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure()
        if th.size:
            fig.add_scatter(x=th, y=d["sample"], mode="markers", marker=dict(size=5, color=BLUE), name="data")
            fig.add_scatter(x=line_x, y=line_y, mode="lines", line=dict(color=RED), name="normal reference")
        return _plotly_layout(fig, title, "Theoretical quantiles", "Sample quantiles")
    fig, ax = _mpl_axes(title, "Theoretical quantiles", "Sample quantiles")
    if th.size:
        ax.scatter(th, d["sample"], s=10, color=BLUE, label="data")
        ax.plot(line_x, line_y, color=RED, label="normal reference")
        ax.legend(frameon=False, fontsize=9)
    return fig


def correlation_heatmap(matrix: pd.DataFrame, method: str) -> Any:
    title = f"{method.title()} correlation matrix"
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure(go.Heatmap(z=matrix.values, x=list(matrix.columns), y=list(matrix.index), zmin=-1, zmax=1,
                                   colorscale="RdBu", reversescale=True, text=np.round(matrix.values, 2),
                                   texttemplate="%{text}"))
        return _plotly_layout(fig, title, height=420)
    n = len(matrix)
    fig, ax = _mpl_axes(title, size=(max(4.5, 1.0 + 0.9 * n), max(3.8, 0.8 + 0.75 * n)))
    ax.grid(False)
    im = ax.imshow(matrix.values, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(n))
    ax.set_xticklabels(matrix.columns, rotation=45, ha="right")
    ax.set_yticks(range(n))
    ax.set_yticklabels(matrix.index)
    for i in range(n):
        for j in range(n):
            v = matrix.values[i, j]
            if np.isfinite(v):
                ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=8,
                        color="white" if abs(v) > 0.6 else "black")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    fig.tight_layout()
    return fig


def scatter(df: pd.DataFrame, x: str, y: str, max_points: int = 20000, seed: int = 0) -> Any:
    data = df[[x, y]].dropna()
    note = ""
    if len(data) > max_points:
        data = data.sample(max_points, random_state=seed)
        note = f" (random sample of {max_points:,})"
    title = f"{y} vs {x}{note}"
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure(go.Scattergl(x=data[x], y=data[y], mode="markers", marker=dict(size=5, opacity=0.6)))
        return _plotly_layout(fig, title, x, y)
    fig, ax = _mpl_axes(title, x, y)
    ax.scatter(data[x], data[y], s=10, alpha=0.6, color=BLUE)
    return fig


def missing_bar(by_column: pd.DataFrame) -> Any:
    title = "Missing values by column (%)"
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        return _plotly_layout(go.Figure(go.Bar(x=by_column["column"], y=by_column["missing_pct"],
                                               marker_color=ORANGE)), title, "", "% missing")
    fig, ax = _mpl_axes(title, "", "% missing")
    ax.bar(by_column["column"].astype(str), by_column["missing_pct"], color=ORANGE)
    for label in ax.get_xticklabels():
        label.set_rotation(45)
        label.set_horizontalalignment("right")
    fig.tight_layout()
    return fig


def quality_trend(trend: pd.DataFrame) -> Any:
    title = "Records per file"
    if active_backend() == "plotly":
        import plotly.graph_objects as go
        fig = go.Figure()
        if not trend.empty:
            fig.add_bar(x=trend["file_name"], y=trend["rows_loaded"], name="loaded", marker_color=GREEN)
            fig.add_bar(x=trend["file_name"], y=trend["rows_quarantined"], name="quarantined", marker_color=RED)
        fig.update_layout(barmode="stack")
        return _plotly_layout(fig, title, "", "Records")
    fig, ax = _mpl_axes(title, "", "Records")
    if not trend.empty:
        names = trend["file_name"].astype(str)
        ax.bar(names, trend["rows_loaded"], color=GREEN, label="loaded")
        ax.bar(names, trend["rows_quarantined"], bottom=trend["rows_loaded"], color=RED, label="quarantined")
        ax.legend(frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(1.0, 1.0))
        for label in ax.get_xticklabels():
            label.set_rotation(30)
            label.set_horizontalalignment("right")
    fig.tight_layout()
    return fig


# --- display ------------------------------------------------------------------------
def to_png(fig: Any) -> bytes:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    FigureCanvasAgg(fig)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    return buf.getvalue()


def to_iframe_html(fig: Any) -> str:
    """Plotly figure in an <iframe srcdoc>; works without a Jupyter plotly extension."""
    page = fig.to_html(full_html=True, include_plotlyjs="cdn", config={"displaylogo": False})
    height = int((fig.layout.height or 450) + 30)
    return (f'<iframe srcdoc="{html.escape(page, quote=True)}" style="width:100%;height:{height}px;'
            f'border:none" sandbox="allow-scripts"></iframe>')


def show(fig: Any) -> None:
    from IPython.display import HTML, Image, display

    if hasattr(fig, "savefig"):  # matplotlib
        display(Image(data=to_png(fig), format="png"))
    elif sys.platform == "emscripten":  # plotly in the browser
        display(HTML(to_iframe_html(fig)))
    else:
        fig.show()

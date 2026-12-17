"""Optional ipywidgets dashboard: every action runs and renders its content.

Skipped when ipywidgets is not installed (e.g. JupyterLite without installs);
the notebook then works through its cells instead.
"""

from __future__ import annotations

import pytest

pytest.importorskip("ipywidgets")

from analytics_platform.app import charts  # noqa: E402
from analytics_platform.app.dashboard import Dashboard  # noqa: E402
from analytics_platform.demo import create_demo_files  # noqa: E402
from conftest import age_all  # noqa: E402


def _buttons(widget):
    import ipywidgets as w
    found = []
    stack = [widget]
    while stack:
        node = stack.pop()
        if isinstance(node, w.Button):
            found.append(node)
        stack.extend(getattr(node, "children", ()))
    return found


def test_dashboard_actions_run(make_platform, incoming, monkeypatch):
    from IPython.display import Markdown

    from analytics_platform.app import dashboard as dashboard_module

    shown: dict[str, list[str]] = {}
    current: list[str] = []

    def fake_display(*objs, **_kw):
        for o in objs:
            current.append(o.data if isinstance(o, Markdown) else type(o).__name__)

    monkeypatch.setattr(dashboard_module, "display", fake_display)
    monkeypatch.setattr(charts, "show", lambda fig: current.append("Figure"))
    create_demo_files(incoming)
    age_all(incoming)
    ap = make_platform()
    ap.scan()
    dash = Dashboard(ap)
    for button in _buttons(dash.tabs):
        current.clear()
        button.click()
        shown[button.description] = list(current)

    for name, items in shown.items():
        assert not any(isinstance(i, str) and i.startswith("**Error:**") for i in items), (name, items)
    assert shown["Analyse variable"].count("Figure") == 3  # histogram, box plot, Q-Q plot
    assert "DataFrame" in shown["Analyse variable"]
    assert shown["Correlations"].count("Figure") == 1
    assert shown["Show quality report"].count("Figure") == 2
    assert any("records** match" in str(i) for i in shown["Show"])
    assert ap.datasets() == ["qc_measurements", "supplier_deliveries"]
    assert any(p.suffix == ".xlsx" for p in ap.settings.export_dir.iterdir())






def test_eda_upload_flow(make_platform, monkeypatch):
    import datetime as dt

    import ipywidgets as w
    from IPython.display import Markdown

    from analytics_platform.app import dashboard as dashboard_module

    seen: list[str] = []
    monkeypatch.setattr(dashboard_module, "display",
                        lambda *objs, **_k: seen.extend(o.data if isinstance(o, Markdown) else type(o).__name__
                                                        for o in objs))
    monkeypatch.setattr(charts, "show", lambda fig: seen.append("Figure"))
    ap = make_platform(datasets=[])
    dash = Dashboard(ap)
    eda = dash.tabs.children[5]
    upload = next(c for c in eda.children if isinstance(c, w.FileUpload))
    content = b"a,b,c\n" + b"".join(f"{i},{i * 2.5},g{i % 2}\n".encode() for i in range(40))
    upload.value = ({"name": "sample.csv", "type": "text/csv", "size": len(content),
                     "content": memoryview(content), "last_modified": dt.datetime.now(dt.timezone.utc)},)
    assert any("sample.csv: 40 rows" in str(s) for s in seen), seen
    assert "Figure" in seen  # correlation heatmap
    plot = next(b for b in eda.children[-2].children if isinstance(b, w.Button))
    seen.clear()
    plot.click()
    assert seen.count("Figure") == 2
    assert ap.datasets() == []  # EDA never writes to the pipeline

"""Interactive notebook dashboard (ipywidgets + Plotly).

Replaces the Streamlit UI from the original plan: Streamlit cannot run inside a
notebook (and not at all in JupyterLite). All logic lives in
:class:`~analytics_platform.core.AnalyticsPlatform`; this module only wires
widgets to it.
"""

from __future__ import annotations

from typing import Any

import ipywidgets as w
import pandas as pd
from IPython.display import Markdown, display

from ..analytics import anomaly_detection, correlations, descriptive
from ..core import FILTER_OPS, AnalyticsPlatform, filter_records, load_for_exploration
from ..ingestion.ingestion_manager import FileResult
from . import charts

def _upload_payload(upload: w.FileUpload) -> tuple[str, bytes] | None:
    """Support ipywidgets 7 (dict) and 8 (tuple) FileUpload values."""
    value = upload.value
    if not value:
        return None
    if isinstance(value, dict):  # ipywidgets 7
        name, item = next(iter(value.items()))
        return name, bytes(item["content"])
    item = value[0]
    return item["name"], bytes(item["content"])


class Dashboard:
    def __init__(self, platform: AnalyticsPlatform) -> None:
        self.ap = platform
        self._dataset_dropdowns: list[w.Dropdown] = []
        self._eda_df: pd.DataFrame | None = None
        self.tabs = w.Tab()
        pages = [
            ("Home", self._home()),
            ("Data Explorer", self._explorer()),
            ("Data Quality", self._quality()),
            ("Statistical Analysis", self._statistics()),
            ("Data Management", self._management()),
            ("Explore a File (EDA)", self._eda()),
        ]
        self.tabs.children = [p for _, p in pages]
        for i, (title, _) in enumerate(pages):
            self.tabs.set_title(i, title)
        self.refresh()

    # Shared helpers ------------------------------------------------------------
    def _dataset_dropdown(self) -> w.Dropdown:
        dd = w.Dropdown(description="Dataset", layout=w.Layout(width="360px"))
        self._dataset_dropdowns.append(dd)
        return dd

    @staticmethod
    def _error(out: w.Output, exc: Exception) -> None:
        with out:
            display(Markdown(f"**Error:** `{type(exc).__name__}: {exc}`"))

    def refresh(self) -> None:
        names = self.ap.datasets()
        for dd in self._dataset_dropdowns:
            current = dd.value
            dd.options = names
            if current in names:
                dd.value = current
            elif names:
                dd.value = names[0]
        self._render_home()

    def _on_scan_results(self, results: list[FileResult]) -> None:
        changed = [r for r in results if r.status not in ("skipped", "pending")]
        if changed:
            self.refresh()
            self._scan_msg.value = f"Last scan: {len(changed)} file(s) processed"
        else:
            self._scan_msg.value = f"Last scan: no new files ({len(results)} checked)"

    # Home ---------------------------------------------------------------------
    def _home(self) -> w.Widget:
        self._home_out = w.Output()
        self._scan_msg = w.HTML()
        scan = w.Button(description="Scan folders now", button_style="primary", icon="refresh")
        self._interval = w.BoundedIntText(value=int(self.ap.settings.monitor["poll_interval_seconds"]), min=5,
                                          max=86400, description="Every (s)", layout=w.Layout(width="180px"))
        self._monitor_btn = w.ToggleButton(description="Auto-refresh off", icon="clock-o")
        self._scan_out = w.Output()

        def on_scan(_: Any) -> None:
            self._scan_out.clear_output()
            with self._scan_out:
                try:
                    results = self.ap.scan()
                    display(results)
                    processed = int((~results["status"].isin(["skipped", "pending"])).sum())
                    self._scan_msg.value = f"Last scan: {processed} file(s) processed ({len(results)} checked)"
                    self.refresh()
                except Exception as exc:  # noqa: BLE001
                    self._error(self._scan_out, exc)

        def on_monitor(change: dict[str, Any]) -> None:
            if change["new"]:
                self.ap.start_monitor(self._interval.value, on_results=self._on_scan_results)
                self._monitor_btn.description = f"Auto-refresh on ({self._interval.value}s)"
                self._monitor_btn.button_style = "success"
            else:
                self.ap.stop_monitor()
                self._monitor_btn.description = "Auto-refresh off"
                self._monitor_btn.button_style = ""

        scan.on_click(on_scan)
        self._monitor_btn.observe(on_monitor, names="value")
        folders = "<br>".join(f"&bull; <code>{f.path}</code>" for f in self.ap.settings.watch_folders) or "none"
        return w.VBox([
            w.HTML(f"<h3>System status</h3><b>Watched folders</b><br>{folders}"),
            w.HBox([scan, self._interval, self._monitor_btn]),
            self._scan_msg, self._scan_out, self._home_out,
        ])

    def _render_home(self) -> None:
        self._home_out.clear_output()
        with self._home_out:
            status = self.ap.status()
            if status.empty:
                display(Markdown("_No datasets yet. Add files to a watched folder and click **Scan folders now**._"))
            else:
                display(Markdown("#### Datasets"))
                display(status)

    # Data explorer --------------------------------------------------------------
    def _explorer(self) -> w.Widget:
        ds = self._dataset_dropdown()
        layer = w.Dropdown(options=[("validated (gold)", "gold"), ("raw (bronze)", "bronze"),
                                    ("quarantine", "quarantine")], value="gold", description="Layer")
        col = w.Dropdown(description="Filter")
        op = w.Dropdown(options=FILTER_OPS, value="==", layout=w.Layout(width="130px"))
        val = w.Text(placeholder="value", layout=w.Layout(width="200px"))
        rows = w.IntSlider(value=50, min=10, max=1000, step=10, description="Rows")
        show = w.Button(description="Show", button_style="primary")
        out = w.Output()

        def on_ds(_: Any) -> None:
            col.options = ["(none)"] + [c for c, _ in self.ap.columns(ds.value)] if ds.value else ["(none)"]
            col.value = "(none)"

        def on_show(_: Any) -> None:
            out.clear_output()
            if not ds.value:
                return
            try:
                df = self.ap.load(ds.value, layer.value)
                if col.value and col.value != "(none)" and col.value in df.columns:
                    df = filter_records(df, col.value, op.value, val.value)
                with out:
                    display(Markdown(f"**{len(df):,} records** match. Showing the first {min(rows.value, len(df))}."))
                    display(df.head(rows.value))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        ds.observe(on_ds, names="value")
        show.on_click(on_show)
        return w.VBox([w.HBox([ds, layer]), w.HBox([col, op, val]), w.HBox([rows, show]), out])

    # Data quality -----------------------------------------------------------------
    def _quality(self) -> w.Widget:
        ds = self._dataset_dropdown()
        run = w.Button(description="Show quality report", button_style="primary")
        export = w.Button(description="Export report (Excel)", icon="download")
        out = w.Output()

        def on_run(_: Any) -> None:
            out.clear_output()
            if not ds.value:
                return
            try:
                r = self.ap.quality_report(ds.value)
                with out:
                    display(Markdown("#### Summary")); display(r.summary)
                    display(Markdown("#### By column")); display(r.by_column)
                    charts.show(charts.missing_bar(r.by_column))
                    charts.show(charts.quality_trend(r.trend))
                    display(Markdown(f"#### Quarantined records ({len(r.quarantine)})"))
                    display(r.quarantine.head(200))
                    display(Markdown(f"#### Issues ({len(r.issues)}, first 200)"))
                    display(r.issues.head(200))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        def on_export(_: Any) -> None:
            if not ds.value:
                return
            try:
                path = self.ap.export_quality_report(ds.value)
                with out:
                    display(Markdown(f"Report saved to `{path}`"))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        run.on_click(on_run)
        export.on_click(on_export)
        return w.VBox([w.HBox([ds, run, export]), out])

    # Statistics ---------------------------------------------------------------------
    def _statistics(self) -> w.Widget:
        ds = self._dataset_dropdown()
        var = w.Dropdown(description="Variable")
        group = w.Dropdown(description="Group by")
        outlier = w.Dropdown(options=[("IQR (Tukey)", "iqr"), ("Modified z-score", "modified_z")],
                             description="Outliers")
        run = w.Button(description="Analyse variable", button_style="primary")
        corr_vars = w.SelectMultiple(description="Variables", rows=6)
        method = w.Dropdown(options=correlations.METHODS, value="pearson", description="Method")
        run_corr = w.Button(description="Correlations", button_style="info")
        out = w.Output()

        def on_ds(_: Any) -> None:
            if not ds.value:
                return
            df = self.ap.load(ds.value)
            nums = descriptive.numeric_columns(df)
            cats = [c for c in descriptive.categorical_columns(df) if df[c].nunique() <= 30]
            var.options = nums
            var.value = nums[0] if nums else None
            corr_vars.options = nums
            corr_vars.value = tuple(nums[:6])
            group.options = ["(none)"] + cats
            group.value = "(none)"

        def on_run(_: Any) -> None:
            out.clear_output()
            if not ds.value or not var.value:
                return
            try:
                df = self.ap.load(ds.value)
                s = df[var.value]
                n = self.ap.normality(ds.value, var.value)
                a = self.ap.settings.analysis
                with out:
                    display(Markdown(f"### {var.value}"))
                    display(self.ap.describe(ds.value, [var.value]).T)
                    display(Markdown("#### Distribution")); display(n.as_frame())
                    for note in n.notes:
                        display(Markdown(f"- {note}"))
                    charts.show(charts.histogram(s, int(a["histogram_bins"])))
                    charts.show(charts.box_plot(df, var.value, None if group.value in (None, "(none)") else group.value,
                                    float(a["outlier_iqr_k"])))
                    charts.show(charts.qq_plot(s))
                    flagged = self.ap.outliers(ds.value, var.value, outlier.value)
                    display(Markdown(f"#### Flagged outliers: {len(flagged)} (flagged for investigation, not removed)"))
                    display(flagged.head(200))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        def on_corr(_: Any) -> None:
            out.clear_output()
            cols = list(corr_vars.value)
            if not ds.value or len(cols) < 2:
                with out:
                    display(Markdown("_Select at least two variables._"))
                return
            try:
                df = self.ap.load(ds.value)
                with out:
                    display(Markdown(f"**{method.value.title()}:** {correlations.METHOD_NOTES[method.value]}"))
                    charts.show(charts.correlation_heatmap(correlations.correlation_matrix(df, cols, method.value),
                                               method.value))
                    display(correlations.correlation_table(df, cols, method.value))
                    if len(cols) == 2:
                        charts.show(charts.scatter(df, cols[0], cols[1], int(self.ap.settings.analysis["max_plot_points"])))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        ds.observe(on_ds, names="value")
        run.on_click(on_run)
        run_corr.on_click(on_corr)
        return w.VBox([
            ds,
            w.HTML("<b>Single variable</b>"), w.HBox([var, group, outlier, run]),
            w.HTML("<b>Relationships</b>"), w.HBox([corr_vars, w.VBox([method, run_corr])]),
            out,
        ])

    # Data management --------------------------------------------------------------
    def _management(self) -> w.Widget:
        ds = self._dataset_dropdown()
        fmt = w.Dropdown(options=["csv", "xlsx", "parquet"], value="csv", description="Format")
        dedup = w.Checkbox(value=False, description="Drop flagged duplicates")
        export = w.Button(description="Export validated data", button_style="primary", icon="download")
        hist = w.Button(description="Processing history", icon="list")
        lineage_file = w.Text(placeholder="file name, e.g. qc_measurements_2026_01.csv", layout=w.Layout(width="360px"))
        lineage = w.Button(description="Show lineage")
        out = w.Output()
        s = self.ap.settings

        def on_export(_: Any) -> None:
            out.clear_output()
            if not ds.value:
                return
            try:
                path = self.ap.export(ds.value, fmt.value, drop_duplicates=dedup.value)
                with out:
                    display(Markdown(f"Exported to `{path}`"))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        def on_hist(_: Any) -> None:
            out.clear_output()
            with out:
                display(self.ap.history())

        def on_lineage(_: Any) -> None:
            out.clear_output()
            with out:
                display(self.ap.lineage(lineage_file.value.strip()))

        export.on_click(on_export)
        hist.on_click(on_hist)
        lineage.on_click(on_lineage)
        info = (f"<b>Configuration</b> (config hash <code>{s.config_hash}</code>)<br>"
                f"Database: <code>{s.database_path}</code><br>Exports: <code>{s.export_dir}</code><br>"
                f"Dataset rules: {', '.join(r.name for r in s.dataset_rules) or 'none'}<br>"
                "Edit <code>analytics_platform/configuration/settings.yaml</code> and re-create the platform "
                "to change folders or rules.")
        return w.VBox([w.HTML(info), w.HBox([ds, fmt, dedup, export]), hist, w.HBox([lineage_file, lineage]), out])

    # Exploratory (independent of the pipeline) ---------------------------------------
    def _eda(self) -> w.Widget:
        upload = w.FileUpload(accept=".csv,.xlsx,.xlsm,.parquet", multiple=False, description="Upload file")
        var = w.Dropdown(description="Variable")
        plot = w.Button(description="Plot variable")
        out = w.Output()
        plot_out = w.Output()

        def on_upload(_: Any) -> None:
            out.clear_output()
            plot_out.clear_output()
            payload = _upload_payload(upload)
            if not payload:
                return
            name, data = payload
            try:
                df, notes = load_for_exploration(data, name, self.ap.settings)
                self._eda_df = df
                numeric = descriptive.numeric_columns(df)
                var.options = numeric
                var.value = numeric[0] if numeric else None
                with out:
                    display(Markdown(f"### {name}: {len(df):,} rows × {df.shape[1]} columns "
                                     "(not added to the pipeline)"))
                    display(pd.DataFrame({"type": notes}))
                    display(df.head(20))
                    num = descriptive.numeric_columns(df)
                    if num:
                        display(Markdown("#### Numeric variables")); display(descriptive.describe(df).T)
                    cat = descriptive.categorical_columns(df)
                    if cat:
                        display(Markdown("#### Categorical variables")); display(descriptive.describe_categorical(df))
                    if len(num) >= 2:
                        charts.show(charts.correlation_heatmap(correlations.correlation_matrix(df, num, "spearman"),
                                                   "spearman"))
            except Exception as exc:  # noqa: BLE001
                self._error(out, exc)

        def on_plot(_: Any) -> None:
            plot_out.clear_output()
            if self._eda_df is None or not var.value:
                return
            s = self._eda_df[var.value]
            with plot_out:
                charts.show(charts.histogram(s))
                charts.show(charts.qq_plot(s))
                flagged, _ = anomaly_detection.iqr_flags(s)
                display(Markdown(f"IQR outliers flagged: **{int(flagged.sum())}**"))

        upload.observe(on_upload, names="value")
        plot.on_click(on_plot)
        return w.VBox([
            w.HTML("Analyse a single file without adding it to the automated pipeline."),
            upload, out, w.HBox([var, plot]), plot_out,
        ])

    def show(self) -> None:
        display(self.tabs)


def launch(platform: AnalyticsPlatform) -> Dashboard:
    dash = Dashboard(platform)
    dash.show()
    return dash

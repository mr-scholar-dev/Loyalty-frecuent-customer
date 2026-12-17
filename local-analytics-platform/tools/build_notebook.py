"""Build notebooks/Local_Analytics_Platform.ipynb.

The notebook embeds the ``analytics_platform`` package as a base64 zip (with its
SHA-256), so JupyterLite users upload ONE file. When the package already exists
next to the notebook (or one folder up, as in this repository), the local copy
is used and the payload is ignored.

Run after changing the package:  python tools/build_notebook.py
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "analytics_platform"
OUT = ROOT / "notebooks" / "Local_Analytics_Platform.ipynb"


def package_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(PACKAGE.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix in (".py", ".yaml"):
                info = zipfile.ZipInfo(str(path.relative_to(ROOT)), date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, path.read_bytes())
    return buf.getvalue()


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n")}


def code(text: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": text.strip("\n")}


def build() -> None:
    payload = package_zip()
    digest = hashlib.sha256(payload).hexdigest()
    b64 = base64.b64encode(payload).decode("ascii")
    version = next(line.split('"')[1] for line in (PACKAGE / "__init__.py").read_text().splitlines()
                   if line.startswith("__version__"))

    cells = [
        md(f"""
# Local Data Analytics Platform — MVP v{version}

Automated folder pipeline + exploratory statistics, running entirely inside this notebook.
**Nothing needs to be installed:** it uses only packages that JupyterLite (*try-jupyter*) and
desktop Jupyter already provide (pandas, NumPy, SciPy, matplotlib, PyYAML, SQLite).

**How to use**

1. **Run ▸ Run All Cells.** The first run loads demo data so you can see every feature.
2. Put your own CSV / Excel (.xlsx) files into the **`data/incoming`** folder: open it in the file
   browser on the left and drag files in (or use the ⬆ upload button).
3. Re-run **Step 2** (or start auto-refresh in Step 9). Then re-run any analysis cell.
   Each analysis cell starts with a few settings in CAPITALS that you can change.

**Data handling:** source files are only read, never changed. Results go to `workspace/`.
In JupyterLite everything stays in *this browser's* storage — nothing is uploaded to a server —
but browser storage can be cleared, so download the exports you need to keep.
"""),
        md("## 0 · Set up"),
        code(f"""
# These imports also tell the browser (JupyterLite) kernel which bundled packages to load.
import sys, base64, hashlib, io, zipfile, pathlib, importlib, importlib.util, tempfile
import sqlite3, yaml, numpy, pandas, scipy.stats, matplotlib

PAYLOAD_SHA256 = "{digest}"
PAYLOAD = "{b64}"
WORK_DIR = pathlib.Path.cwd()   # your data/ and workspace/ folders live here (visible in the file browser)

def _import_platform(root):
    # Python caches folder listings; drop stale ones so a folder created a moment ago is found.
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    for name in [m for m in sys.modules if m == "analytics_platform" or m.startswith("analytics_platform.")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    return importlib.import_module("analytics_platform")

def _extract(target):
    data = base64.b64decode(PAYLOAD)
    if hashlib.sha256(data).hexdigest() != PAYLOAD_SHA256:
        raise RuntimeError("Embedded package is corrupted (checksum mismatch); re-download the notebook.")
    zipfile.ZipFile(io.BytesIO(data)).extractall(target)

def _setup_platform():
    problems = []
    for root in (WORK_DIR, WORK_DIR.parent):                      # 1) code already next to the notebook
        if (root / "analytics_platform" / "__init__.py").exists():
            try:
                return _import_platform(root), root, "existing copy", False
            except ImportError as exc:                           # e.g. an incomplete folder: re-extract below
                problems.append(f"{{root}}: {{exc}}")
    plans = ((WORK_DIR, False, "extracted from this notebook"),   # 2) unpack beside the notebook
             (pathlib.Path(tempfile.mkdtemp(prefix="analytics_")), True,
              "extracted to a temporary folder (fallback)"))      # 3) fallback: unpack to private memory
    for root, relocated, label in plans:
        try:
            _extract(root)
            return _import_platform(root), root, label, relocated
        except (ImportError, OSError) as exc:
            problems.append(f"{{root}}: {{exc}}")
    raise RuntimeError("Could not load analytics_platform. Tried: " + " | ".join(problems))

analytics_platform, PROJECT_ROOT, source, RELOCATED = _setup_platform()
# In the fallback the code is not beside the notebook, so keep data/ and workspace/ beside the notebook.
WORK_OVERRIDES = {{}} if not RELOCATED else {{
    "watch_folders": [str(WORK_DIR / "data" / "incoming")],
    "storage": {{"database_path": str(WORK_DIR / "workspace" / "analytics.sqlite"),
                "export_dir": str(WORK_DIR / "workspace" / "exports"),
                "log_file": str(WORK_DIR / "workspace" / "logs" / "pipeline.log")}},
}}

print(f"analytics_platform {{analytics_platform.__version__}}: {{source}} [{{PROJECT_ROOT}}]")
print("Environment:", "JupyterLite (browser)" if sys.platform == "emscripten" else "desktop Jupyter")
optional = {{m: importlib.util.find_spec(m) is not None for m in ("ipywidgets", "plotly", "pyarrow")}}
print("Optional extras (not required):", ", ".join(f"{{k}} {{'yes' if v else 'no'}}" for k, v in optional.items()))
"""),
        md("""
## 1 · Configure

Rules live in `analytics_platform/configuration/settings.yaml` (watched folders, missing-value
tokens, date formats, dataset rules, acceptable ranges). You can edit that file in the file browser
and re-run this cell. Set `LOAD_DEMO_DATA = False` to work with your own files only.
"""),
        code("""
from IPython.display import Markdown, display
import pandas as pd
from analytics_platform import AnalyticsPlatform, explore_file, filter_records
from analytics_platform.analytics import correlations, descriptive
from analytics_platform.app import charts
from analytics_platform.demo import create_demo_files
pd.set_option("display.max_columns", 50)

LOAD_DEMO_DATA = True

if "ap" in globals():
    ap.close()  # re-running this cell: release the previous session cleanly
ap = AnalyticsPlatform.from_config(**WORK_OVERRIDES)
incoming = ap.settings.watch_folders[0].path
if LOAD_DEMO_DATA and not any(incoming.iterdir()):
    for p in create_demo_files(incoming):
        print("demo file:", p.name)
print("Watched folder:", incoming)
print("Database:      ", ap.settings.database_path)
print("Charts:        ", charts.active_backend())
"""),
        md("""
## 2 · Run the pipeline  ↻ *re-run after adding files*

Each new or modified file is read → standardised → validated → stored in one transaction.
Identical files are recognised by fingerprint and never loaded twice; files with a different
structure are kept apart unless a rule in `settings.yaml` maps them together.
"""),
        code("""
import time
time.sleep(ap.settings.ingestion["settle_seconds"])  # let just-copied files finish writing
display(ap.scan())
ap.status()
"""),
        code("ap.history()"),
        md("## 3 · Explore the data"),
        code("""
DATASET = "qc_measurements" if "qc_measurements" in ap.datasets() else ap.datasets()[0]
LAYER = "gold"          # "gold" = validated, "bronze" = raw as received, "quarantine" = rejected records
FILTER = None           # e.g. ("ph", ">", "7.3")  or  ("instrument", "==", "A1")  or  ("operator", "is missing", "")
ROWS = 20

print("Datasets:", ap.datasets())
print("Columns: ", ", ".join(f"{c} ({t})" for c, t in ap.columns(DATASET)))
data = ap.load(DATASET, LAYER)
if FILTER:
    data = filter_records(data, *FILTER)
display(Markdown(f"**{len(data):,} records** in `{DATASET}` ({LAYER})"))
data.head(ROWS)
"""),
        md("## 4 · Data quality\nRecords failing critical checks are **quarantined** with the reason — never silently fixed or dropped."),
        code("""
report = ap.quality_report(DATASET)
display(report.summary)
display(report.by_column)
charts.show(charts.quality_trend(report.trend))
charts.show(charts.missing_bar(report.by_column))
display(Markdown(f"#### Quarantined records ({len(report.quarantine)})"))
display(report.quarantine)
report.issues.head(50)
"""),
        md("## 5 · Statistics for one variable"),
        code("""
df = ap.load(DATASET)
numeric = descriptive.numeric_columns(df)
print("Numeric variables:", numeric)

VARIABLE = numeric[0]
GROUP_BY = None          # e.g. "instrument" to compare groups in the box plot
OUTLIER_METHOD = "iqr"   # "iqr" or "modified_z"

display(ap.describe(DATASET, [VARIABLE]).T)
result = ap.normality(DATASET, VARIABLE)
display(result.as_frame())
for note in result.notes:
    print("•", note)
charts.show(charts.histogram(df[VARIABLE], int(ap.settings.analysis["histogram_bins"])))
charts.show(charts.box_plot(df, VARIABLE, GROUP_BY))
charts.show(charts.qq_plot(df[VARIABLE]))
display(Markdown("#### Flagged outliers (for investigation, not removed)"))
ap.outliers(DATASET, VARIABLE, OUTLIER_METHOD)
"""),
        md("## 6 · Relationships between variables"),
        code("""
METHOD = "spearman"      # "pearson", "spearman" or "kendall"
VARIABLES = None         # None = all numeric variables, or e.g. ["ph", "osmolality"]

cols = VARIABLES or descriptive.numeric_columns(df)
display(Markdown(f"**{METHOD.title()}:** {correlations.METHOD_NOTES[METHOD]}"))
charts.show(charts.correlation_heatmap(correlations.correlation_matrix(df, cols, METHOD), METHOD))
if len(cols) == 2:
    charts.show(charts.scatter(df, cols[0], cols[1], int(ap.settings.analysis["max_plot_points"])))
ap.correlations(DATASET, cols, method=METHOD)
"""),
        md("""
## 7 · Explore a single file (not added to the pipeline)

Upload any CSV / Excel file with the file browser (e.g. into the same folder as this notebook)
and put its name below. It is analysed in memory only.
"""),
        code("""
EDA_FILE = None          # e.g. "my_measurements.csv"

if EDA_FILE:
    eda, types = explore_file(EDA_FILE, ap.settings)
    display(Markdown(f"**{EDA_FILE}: {len(eda):,} rows × {eda.shape[1]} columns**"))
    display(pd.DataFrame({"type": types}))
    display(eda.head(10))
    eda_num = descriptive.numeric_columns(eda)
    if eda_num:
        display(descriptive.describe(eda).T)
        charts.show(charts.histogram(eda[eda_num[0]]))
    if len(eda_num) >= 2:
        charts.show(charts.correlation_heatmap(correlations.correlation_matrix(eda, eda_num, "spearman"), "spearman"))
    cat = descriptive.categorical_columns(eda)
    if cat:
        display(descriptive.describe_categorical(eda))
else:
    print("Set EDA_FILE to a file name to analyse it.")
"""),
        md("## 8 · Export\nFiles are written to `workspace/exports`. Right-click a file in the file browser ▸ **Download**."),
        code("""
EXPORT_FORMAT = "xlsx"   # "csv" or "xlsx"
DROP_DUPLICATES = False  # flagged duplicates are kept unless you choose otherwise

print(ap.export(DATASET, EXPORT_FORMAT, drop_duplicates=DROP_DUPLICATES))
print(ap.export_quality_report(DATASET))
"""),
        md("""
## 9 · Auto-refresh (optional)

Scans the watched folder every `INTERVAL_SECONDS` while this notebook is open; the line below
updates after each scan. Run `ap.stop_monitor()` to stop. Re-run the analysis cells to see new data.
"""),
        code("""
from datetime import datetime
INTERVAL_SECONDS = 30

status_line = display(Markdown("Starting monitor…"), display_id=True)

def _on_scan(results):
    changed = [f"{r.file_name} ({r.status})" for r in results if r.status not in ("skipped", "pending")]
    summary = ", ".join(changed) if changed else "no new files"
    status_line.update(Markdown(f"**Last scan {datetime.now():%H:%M:%S}:** {summary}"))

monitor = ap.start_monitor(INTERVAL_SECONDS, on_results=_on_scan)
"""),
        code("""
# ap.stop_monitor()
# Lineage: every transformation applied to a file
ap.lineage(ap.history()["file_name"].iloc[-1])
"""),
        md("## 10 · Interactive dashboard (only if ipywidgets is available)"),
        code("""
if importlib.util.find_spec("ipywidgets"):
    from analytics_platform.app.dashboard import launch
    dashboard = launch(ap)
else:
    print("ipywidgets is not available here; everything above works without it.")
"""),
    ]
    nb = {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python (Pyodide)", "language": "python", "name": "python"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    for i, cell in enumerate(nb["cells"]):
        cell["id"] = f"cell-{i:02d}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KiB, payload sha256 {digest[:12]})")


if __name__ == "__main__":
    build()

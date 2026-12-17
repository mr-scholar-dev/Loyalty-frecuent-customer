# Local Data Analytics Platform — MVP v0.1

A local-first, modular Python analytics platform that imports, validates and analyses
CSV and Excel files, delivered as a **Jupyter notebook** that runs in the browser
(JupyterLite / *try-jupyter*) or in desktop Jupyter Notebook / JupyterLab.

**No installation required.** It uses only packages already bundled with JupyterLite
(Pyodide) and Anaconda: pandas, NumPy, SciPy, matplotlib, PyYAML and SQLite. Excel files are
read and written with a built-in reader/writer (no openpyxl). ipywidgets, Plotly and pyarrow are
used automatically if present but are never required.

It implements the **Version 0.1 MVP** from the project plan (§11) plus the initial methods of
the statistical engine (descriptive, distribution, correlation, outlier detection).

## Quick start

### In the browser (JupyterLite, e.g. https://jupyter.org/try-jupyter)

1. Upload **`notebooks/Local_Analytics_Platform.ipynb`** (one file: the package is embedded and
   checked against a SHA-256 checksum when extracted).
2. Open it and choose **Run ▸ Run All Cells**. The first run loads demo data.
3. Drag your own files into the **`data/incoming`** folder in the file browser, re-run
   **Step 2**, then re-run the analysis cells (each has its settings in CAPITALS at the top).

### Desktop Jupyter

Open `notebooks/Local_Analytics_Platform.ipynb` (Anaconda already has every required package).

The notebook uses the package in this folder directly. To watch a real folder on your
computer, set `watch_folders` in `analytics_platform/configuration/settings.yaml`.

### Tests (developers only)

```bash
pip install -r requirements.txt
pytest -q
```

## What the MVP does

| Capability (plan §11) | Where |
|---|---|
| Select/watch a folder; detect CSV, Excel and Parquet files | `ingestion/ingestion_manager.py` (`discover`, `scan`) |
| Refresh when new files appear | `ingestion/file_monitor.py` (scheduled scans), dashboard *Auto-refresh* |
| Combine compatible datasets; keep different structures apart | `transformation/schema_mapping.py`, dataset rules in `settings.yaml` |
| Validate missing values, duplicates, types, ranges, allowed values, consistency, timeliness | `validation/quality_checks.py`, `validation/quality_report.py` |
| Quarantine records failing critical checks (with reasons) | `quarantine__<dataset>` tables |
| Preview, filter, quality, statistics, single-file EDA, export, auto-refresh | Notebook cells (parameters in CAPITALS); optional `app/dashboard.py` tabs when ipywidgets is present |
| Descriptive statistics, histograms, box plots, Q-Q plots, correlation matrices | `analytics/`, `app/charts.py` (matplotlib; Plotly if installed) |
| Excel without extra packages | `ingestion/xlsx.py` (standard-library reader and writer) |
| Export cleaned datasets and quality reports | `core.py` (`export`, `export_quality_report`) |
| Processing history and transformation lineage | `file_history`, `transform_log` tables |

### Data layers (SQLite, `workspace/analytics.sqlite`)

| Layer | Table | Content |
|---|---|---|
| Bronze | `bronze__<dataset>` | Every value exactly as read (text), with `_file_id`, `_source_row`, `_ingested_at`. Never deleted. |
| Silver | `silver__<dataset>` | Typed, standardised, validated records. |
| Quarantine | `quarantine__<dataset>` | Raw records that failed critical checks + `_reasons`. |
| Gold | `gold__<dataset>` (view) | Silver + `_is_duplicate` flag (first occurrence unflagged). Profiles are computed on demand and cached. |
| Catalog | `datasets`, `file_history`, `transform_log`, `quality_issues` | Schema, SHA-256 fingerprints, status, config hash and pipeline version for every file, every step applied, every issue found. |

## MVP acceptance criteria → automated tests

All in `tests/test_acceptance.py`. Full suite: 68 tests pass on Python 3.13 with every optional
extra installed, and 62 pass (4 skipped: optional extras) in an environment that mirrors JupyterLite
exactly (Python 3.12, pandas 2.2.3, NumPy 2.0.2, SciPy 1.14.1, matplotlib 3.8.4, nothing else).

| Criterion | Test |
|---|---|
| Source files remain unchanged | `test_source_files_remain_unchanged` |
| Reprocessing the same file does not duplicate records (also when renamed) | `test_reprocessing_does_not_duplicate_records` |
| Incompatible schemas generate clear errors | `test_incompatible_schema_is_rejected_with_clear_error`, `test_different_structures_are_not_combined_without_rule` |
| Transformations are reproducible | `test_transformations_are_reproducible` |
| Statistical results match independently verified calculations | `tests/test_statistics.py` (closed-form formulas, Excel-equivalent definitions) |
| New files incorporated without restarting | `test_new_files_are_incorporated_without_restart`, `test_monitor_picks_up_new_files` |
| Failed processing does not corrupt existing data | `test_failed_processing_does_not_corrupt_existing_data` (simulated failure mid-load → full rollback) |

## Architecture decisions (answers to plan §12)

Target environment: a notebook in the browser **where nothing can be installed**. That changed
several of the initial recommendations:

| Decision | Plan | Implemented | Why |
|---|---|---|---|
| Interface | Streamlit | **Notebook cells with parameters**; optional ipywidgets dashboard | Streamlit runs as a separate web server and cannot run in a notebook. ipywidgets is not bundled with JupyterLite. |
| Visualization | Plotly | **matplotlib** (bundled); Plotly used if already installed | Plotly is not bundled with JupyterLite and cannot be installed here. |
| Excel | pandas + openpyxl | **Built-in .xlsx reader/writer** (standard library) | openpyxl is not bundled; one reader everywhere also gives identical raw values in every environment. |
| Database | DuckDB | **SQLite (Python standard library)**, in memory, saved atomically to one file after each batch | Available in every Python including JupyterLite's Pyodide; no native driver. Browser storage does not support the file locking a live on-disk database needs. DuckDB remains the upgrade path for desktop deployments with 10M+ rows. |
| Processing | Pandas + Polars | **Pandas only** | One engine is simpler to maintain and validate; Polars is not available in Pyodide. Parquet needs pyarrow, which is optional. |
| File monitoring | Watchdog | **Scheduled polling** on the notebook's event loop + fingerprints | JupyterLite has no threads or OS file events; polling is also more reliable on network drives. |
| Validation | Pandera | **Native rule engine** driven by `settings.yaml` | Avoids a heavy dependency; rules (required, ranges, allowed values, consistency) are explicit and testable. |
| Configuration | YAML | YAML + runtime overrides from the notebook | UI editing of rules is a later phase. |
| Statistics | SciPy + Statsmodels | SciPy (Statsmodels not needed for the MVP methods) | Each method's conventions are documented and verified in `tests/test_statistics.py`. |

## Project structure

```
local-analytics-platform/
├── analytics_platform/
│   ├── core.py                  # AnalyticsPlatform facade (used by notebook and dashboard)
│   ├── config.py                # settings loading/validation, config hash
│   ├── demo.py                  # synthetic demo files (no real data)
│   ├── app/                     # charts.py (matplotlib / optional Plotly), dashboard.py (optional ipywidgets)
│   ├── ingestion/               # file_reader, xlsx (built-in Excel), ingestion_manager, file_monitor
│   ├── transformation/          # standardization, cleaning, schema_mapping
│   ├── validation/              # schema_validator, quality_checks, quality_report
│   ├── analytics/               # descriptive, distributions, correlations, anomaly_detection
│   ├── storage/                 # database.py (bronze/silver/gold/quarantine)
│   └── configuration/settings.yaml
├── notebooks/Local_Analytics_Platform.ipynb   # generated by tools/build_notebook.py
├── tests/
├── tools/build_notebook.py
└── requirements.txt
```

After changing the package, regenerate the notebook: `python tools/build_notebook.py`.

## Limitations of this version

- **JupyterLite cannot read folders on your computer.** The watched folder is a folder in
  JupyterLite's file browser; files must be uploaded (drag and drop) into it. Desktop Jupyter
  can watch real local or network folders.
- **JupyterLite storage lives in the browser** and can be cleared by the browser or IT policy.
  Export results you need to keep. Memory is limited (roughly 2 GB in the browser), so the
  1M/10M-row benchmarks in plan §8 apply to desktop Jupyter, and even there the in-memory
  SQLite design should be benchmarked before committing to those sizes.
- Auto-refresh runs only while the notebook kernel is running.
- Charts are static images (matplotlib) unless Plotly is available. Excel support covers cell
  values of `.xlsx` files (not legacy `.xls`); Parquet requires pyarrow.
- Not yet implemented (later phases): hypothesis tests (§4.4), time-series analysis (§4.5),
  Isolation Forest / LOF (§4.6), the recommendation engine (§6), saved analysis
  configurations, relationship (integrity) checks between datasets.
- Verified with automated tests and a full notebook run in CPython 3.12 with exactly the library
  versions bundled in Pyodide 0.27 (checked against Pyodide's published package lists 0.26–0.28).
  The notebook has **not yet been run inside an actual JupyterLite browser session**; do a first
  run there before relying on it.

## Governance

Local-first, no data sent anywhere by the platform, sources opened read-only, outputs refused
inside watched folders, every file traced by SHA-256 + config hash + pipeline version.
Any use with regulated QC records still requires internal IT, Quality and CSV/CSA review
(plan §9). The public *try-jupyter* site is a demo service, so a validated deployment should
use an internally hosted JupyterLite or JupyterLab.

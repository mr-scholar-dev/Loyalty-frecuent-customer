"""Synthetic demo files that exercise every pipeline path (no real data)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .ingestion.xlsx import write_xlsx


def _qc_frame(rng: np.random.Generator, start: str, n: int) -> pd.DataFrame:
    dates = pd.date_range(start, periods=n, freq="D")
    temp_f = rng.normal(71.6, 1.2, n)
    return pd.DataFrame({
        "Lot No": [f"L{1000 + i}" for i in range(n)],
        "Test Date": dates.strftime("%Y-%m-%d"),
        "Instrument": rng.choice(["A1", "A2", "B1"], n),
        "pH": rng.normal(7.2, 0.12, n).round(3),
        "Osmolality": rng.normal(285, 8, n).round(1),
        "Temperature F": temp_f.round(2),
        "Operator": rng.choice(["ana", "luis", "mei"], n),
    })


def create_demo_files(folder: str | Path, seed: int = 42) -> list[Path]:
    """Write demo files into ``folder`` and return their paths.

    * two compatible monthly QC files (combined into ``qc_measurements``);
    * an Excel file with the same structure;
    * deliberate problems: a missing lot number, an unreadable pH, an
      out-of-range osmolality (critical), a pH outside spec (warning), a
      duplicate record and an unknown instrument;
    * an unrelated file with a different structure (kept as its own dataset).
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    jan = _qc_frame(rng, "2026-01-01", 31).astype(object)
    jan.loc[3, "Lot No"] = ""            # required value missing -> quarantine
    jan.loc[5, "pH"] = "seven"           # unreadable number -> quarantine
    jan.loc[8, "Osmolality"] = 410       # critical range -> quarantine
    jan.loc[10, "pH"] = 7.9              # warning range -> flagged, kept
    jan.loc[12, "Instrument"] = "Z9"     # not an allowed value -> quarantine
    jan = pd.concat([jan, jan.iloc[[15]]], ignore_index=True)  # duplicate -> flagged
    feb = _qc_frame(rng, "2026-02-01", 28)
    mar = _qc_frame(rng, "2026-03-01", 31)

    paths = [folder / "qc_measurements_2026_01.csv", folder / "qc_measurements_2026_02.csv",
             folder / "qc_measurements_2026_03.xlsx", folder / "supplier_deliveries.csv"]
    jan.to_csv(paths[0], index=False)
    feb.to_csv(paths[1], index=False)
    write_xlsx(paths[2], {"March": mar})
    pd.DataFrame({
        "delivery_id": [f"D{i:03d}" for i in range(1, 16)],
        "supplier": rng.choice(["North", "South", "East"], 15),
        "delivered_on": pd.date_range("2026-01-05", periods=15, freq="7D").strftime("%d/%m/%Y"),
        "units": rng.integers(50, 500, 15),
        "on_time": rng.choice(["yes", "no"], 15, p=[0.8, 0.2]),
    }).to_csv(paths[3], index=False)
    return paths

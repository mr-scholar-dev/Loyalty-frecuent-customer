from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analytics_platform import AnalyticsPlatform  # noqa: E402

try:
    import plotly.io as pio

    pio.renderers.default = "json"  # never open a browser during tests
except ImportError:  # plotly is optional
    pass


def age(path: Path, seconds: float = 60) -> None:
    """Make a file look older than the settle time."""
    t = time.time() - seconds
    os.utime(path, (t, t))


def age_all(folder: Path) -> None:
    for p in folder.iterdir():
        age(p)


@pytest.fixture
def make_platform(tmp_path: Path) -> Iterator[Callable[..., AnalyticsPlatform]]:
    created: list[AnalyticsPlatform] = []

    def _make(datasets: list[dict[str, Any]] | None = None, workspace: str = "ws", **extra: Any) -> AnalyticsPlatform:
        overrides: dict[str, Any] = {
            "watch_folders": [str(tmp_path / "incoming")],
            "storage": {
                "database_path": str(tmp_path / workspace / "analytics.sqlite"),
                "export_dir": str(tmp_path / workspace / "exports"),
                "log_file": str(tmp_path / workspace / "pipeline.log"),
            },
            **extra,
        }
        if datasets is not None:
            overrides["datasets"] = datasets
        ap = AnalyticsPlatform.from_config(**overrides)
        created.append(ap)
        return ap

    (tmp_path / "incoming").mkdir()
    yield _make
    for ap in created:
        ap.close()


@pytest.fixture
def incoming(tmp_path: Path) -> Path:
    return tmp_path / "incoming"

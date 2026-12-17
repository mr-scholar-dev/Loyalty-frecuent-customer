"""Configuration loading and validation.

All processing rules live in ``configuration/settings.yaml``. Paths in the file
are resolved relative to the YAML file's own folder, so the project can be moved
(or uploaded to JupyterLite) without editing hard-coded paths.
"""

from __future__ import annotations

import copy
import fnmatch
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "configuration" / "settings.yaml"

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xlsm", ".parquet"}

DEFAULTS: dict[str, Any] = {
    "watch_folders": [],
    "file_types": [".csv", ".xlsx", ".parquet"],
    "storage": {
        "database_path": "workspace/analytics.sqlite",
        "export_dir": "workspace/exports",
        "log_file": "workspace/logs/pipeline.log",
    },
    "ingestion": {
        "settle_seconds": 2,
        "modified_file_policy": "replace",
        "auto_create_datasets": True,
        "csv_delimiter": "auto",
        "encodings": ["utf-8-sig", "latin-1"],
        "excel_sheet": 0,
    },
    "transformation": {
        "null_tokens": ["", "NA", "N/A", "n/a", "na", "null", "NULL", "None", "none", "-", "NaN", "nan"],
        "strip_whitespace": True,
        "type_inference_threshold": 0.95,
        "date_formats": ["ISO8601", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M"],
    },
    "monitor": {"poll_interval_seconds": 30},
    "analysis": {
        "percentiles": [0.05, 0.25, 0.5, 0.75, 0.95],
        "histogram_bins": 30,
        "max_plot_points": 20000,
        "outlier_iqr_k": 1.5,
        "outlier_modified_z": 3.5,
    },
    "datasets": [],
}

_DATASET_RULE_KEYS = {
    "name",
    "file_pattern",
    "column_mapping",
    "expected_columns",
    "required_columns",
    "unique_key",
    "ranges",
    "allowed_values",
    "consistency",
    "unit_conversions",
    "max_file_age_hours",
}


class ConfigError(ValueError):
    """Raised when the configuration is missing values or is inconsistent."""


@dataclass(frozen=True)
class WatchFolder:
    path: Path
    recursive: bool = False


@dataclass(frozen=True)
class DatasetRule:
    """Explicit rule binding files (by pattern) to a named dataset."""

    name: str
    file_pattern: str
    column_mapping: dict[str, str] = field(default_factory=dict)
    expected_columns: tuple[str, ...] | None = None
    required_columns: tuple[str, ...] = ()
    unique_key: tuple[str, ...] = ()
    ranges: dict[str, dict[str, Any]] = field(default_factory=dict)
    allowed_values: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    consistency: tuple[str, ...] = ()
    unit_conversions: dict[str, dict[str, Any]] = field(default_factory=dict)
    max_file_age_hours: float | None = None

    def matches(self, file_name: str) -> bool:
        return fnmatch.fnmatch(file_name.lower(), self.file_pattern.lower())


@dataclass(frozen=True)
class Settings:
    raw: dict[str, Any]
    base_dir: Path
    watch_folders: tuple[WatchFolder, ...]
    file_types: tuple[str, ...]
    database_path: Path
    export_dir: Path
    log_file: Path
    dataset_rules: tuple[DatasetRule, ...]

    # Convenience accessors for nested sections -------------------------
    @property
    def ingestion(self) -> dict[str, Any]:
        return self.raw["ingestion"]

    @property
    def transformation(self) -> dict[str, Any]:
        return self.raw["transformation"]

    @property
    def monitor(self) -> dict[str, Any]:
        return self.raw["monitor"]

    @property
    def analysis(self) -> dict[str, Any]:
        return self.raw["analysis"]

    @property
    def config_hash(self) -> str:
        """Stable hash of the effective PROCESSING rules; stored with every
        processed file so each result can be traced to the rules that produced it.
        Locations (folders, storage) and monitor timing are excluded: moving the
        project does not change how data is transformed."""
        rules = {k: v for k, v in self.raw.items() if k not in ("watch_folders", "storage", "monitor")}
        payload = json.dumps(rules, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def rule_for(self, file_name: str) -> DatasetRule | None:
        for rule in self.dataset_rules:
            if rule.matches(file_name):
                return rule
        return None

    def rule_by_name(self, dataset: str) -> DatasetRule | None:
        for rule in self.dataset_rules:
            if rule.name == dataset:
                return rule
        return None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _resolve(base_dir: Path, value: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(str(value)))
    path = Path(expanded)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _parse_rule(entry: dict[str, Any], index: int) -> DatasetRule:
    if not isinstance(entry, dict):
        raise ConfigError(f"datasets[{index}] must be a mapping")
    unknown = set(entry) - _DATASET_RULE_KEYS
    if unknown:
        raise ConfigError(f"datasets[{index}] has unknown keys: {sorted(unknown)}")
    for key in ("name", "file_pattern"):
        if not entry.get(key):
            raise ConfigError(f"datasets[{index}] requires '{key}'")
    from .transformation.standardization import sanitize_identifier

    name = sanitize_identifier(str(entry["name"]))
    expected = entry.get("expected_columns")
    allowed = {k: tuple(v) for k, v in (entry.get("allowed_values") or {}).items()}
    for col, spec in (entry.get("ranges") or {}).items():
        if not isinstance(spec, dict) or not ({"min", "max"} & set(spec)):
            raise ConfigError(f"datasets[{index}].ranges.{col} needs 'min' and/or 'max'")
        if spec.get("severity", "warning") not in ("warning", "critical"):
            raise ConfigError(f"datasets[{index}].ranges.{col}.severity must be warning|critical")
    for col, spec in (entry.get("unit_conversions") or {}).items():
        if not isinstance(spec, dict) or "factor" not in spec:
            raise ConfigError(f"datasets[{index}].unit_conversions.{col} needs 'factor'")
    return DatasetRule(
        name=name,
        file_pattern=str(entry["file_pattern"]),
        column_mapping={str(k): str(v) for k, v in (entry.get("column_mapping") or {}).items()},
        expected_columns=tuple(expected) if expected else None,
        required_columns=tuple(entry.get("required_columns") or ()),
        unique_key=tuple(entry.get("unique_key") or ()),
        ranges=dict(entry.get("ranges") or {}),
        allowed_values=allowed,
        consistency=tuple(entry.get("consistency") or ()),
        unit_conversions=dict(entry.get("unit_conversions") or {}),
        max_file_age_hours=entry.get("max_file_age_hours"),
    )


def build_settings(raw_override: dict[str, Any] | None, base_dir: Path) -> Settings:
    raw = _deep_merge(DEFAULTS, raw_override or {})

    folders: list[WatchFolder] = []
    for i, item in enumerate(raw.get("watch_folders") or []):
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict) or not item.get("path"):
            raise ConfigError(f"watch_folders[{i}] needs a 'path'")
        folders.append(WatchFolder(_resolve(base_dir, item["path"]), bool(item.get("recursive", False))))

    file_types = tuple(sorted({("." + t.lstrip(".")).lower() for t in raw["file_types"]}))
    unsupported = set(file_types) - SUPPORTED_EXTENSIONS
    if unsupported:
        raise ConfigError(f"Unsupported file_types {sorted(unsupported)}; supported: {sorted(SUPPORTED_EXTENSIONS)}")

    storage = raw["storage"]
    db_path = _resolve(base_dir, storage["database_path"])
    export_dir = _resolve(base_dir, storage["export_dir"])
    log_file = _resolve(base_dir, storage["log_file"])

    # Outputs must never land inside a monitored folder: they would be re-ingested
    # and the platform must not write into source locations (read-only sources).
    for folder in folders:
        for label, p in (("database_path", db_path), ("export_dir", export_dir), ("log_file", log_file)):
            if _is_within(p, folder.path):
                raise ConfigError(f"storage.{label} ({p}) must not be inside watched folder {folder.path}")

    policy = raw["ingestion"]["modified_file_policy"]
    if policy not in ("replace", "keep_both"):
        raise ConfigError("ingestion.modified_file_policy must be 'replace' or 'keep_both'")
    threshold = float(raw["transformation"]["type_inference_threshold"])
    if not 0.5 <= threshold <= 1.0:
        raise ConfigError("transformation.type_inference_threshold must be between 0.5 and 1.0")

    rules = tuple(_parse_rule(entry, i) for i, entry in enumerate(raw.get("datasets") or []))
    names = [r.name for r in rules]
    if len(names) != len(set(names)):
        raise ConfigError("Dataset rule names must be unique")

    return Settings(
        raw=raw,
        base_dir=base_dir,
        watch_folders=tuple(folders),
        file_types=file_types,
        database_path=db_path,
        export_dir=export_dir,
        log_file=log_file,
        dataset_rules=rules,
    )


def load_settings(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    """Load settings from YAML (default: the packaged settings.yaml).

    ``overrides`` are deep-merged on top, which is how the notebook points the
    pipeline at a folder chosen at runtime without editing the file.
    """
    config_path = Path(path).resolve() if path else DEFAULT_CONFIG_PATH
    if not config_path.exists():
        raise ConfigError(f"Configuration file not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError("settings.yaml must contain a mapping at the top level")
    if overrides:
        data = _deep_merge(data, overrides)
    return build_settings(data, config_path.parent)

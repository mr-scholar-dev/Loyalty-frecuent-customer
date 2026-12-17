"""Schema signatures, explicit column mappings and schema comparison.

Files are only combined when their standardised structure is identical, or when
an explicit dataset rule maps them onto the same columns.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import pandas as pd

from .standardization import sanitize_identifier


def schema_signature(columns: list[str]) -> str:
    """Order-independent fingerprint of a set of standardised column names."""
    joined = "|".join(sorted(columns))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def standardize_mapping(mapping: dict[str, str]) -> dict[str, str]:
    """Normalise both sides of a user mapping so 'Lot No' and 'lot_no' both match."""
    return {sanitize_identifier(k): sanitize_identifier(v) for k, v in mapping.items()}


def apply_column_mapping(df: pd.DataFrame, mapping: dict[str, str]) -> tuple[pd.DataFrame, dict[str, str]]:
    """Rename standardised columns using ``mapping``; return the frame and renames applied."""
    std = standardize_mapping(mapping)
    applied = {c: std[c] for c in df.columns if c in std and std[c] != c}
    if not applied:
        return df, {}
    renamed = df.rename(columns=applied)
    if renamed.columns.duplicated().any():
        dupes = sorted(set(renamed.columns[renamed.columns.duplicated()]))
        raise SchemaMismatchError(f"Column mapping produces duplicate columns: {dupes}")
    return renamed, applied


@dataclass(frozen=True)
class SchemaDiff:
    missing: tuple[str, ...]
    unexpected: tuple[str, ...]

    @property
    def compatible(self) -> bool:
        return not self.missing and not self.unexpected

    def describe(self) -> str:
        parts = []
        if self.missing:
            parts.append(f"missing columns {list(self.missing)}")
        if self.unexpected:
            parts.append(f"unexpected columns {list(self.unexpected)}")
        return "; ".join(parts) if parts else "schemas match"


class SchemaMismatchError(ValueError):
    """A file's structure is incompatible with its target dataset."""


def compare_schema(actual: list[str], expected: list[str]) -> SchemaDiff:
    a, e = set(actual), set(expected)
    return SchemaDiff(missing=tuple(sorted(e - a)), unexpected=tuple(sorted(a - e)))

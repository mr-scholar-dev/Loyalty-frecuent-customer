"""File-level schema validation against the target dataset."""

from __future__ import annotations

from ..transformation.schema_mapping import SchemaMismatchError, compare_schema
from ..transformation.standardization import sanitize_identifier


def validate_schema(columns: list[str], expected: list[str] | None, dataset: str, file_name: str) -> None:
    """Raise :class:`SchemaMismatchError` with a clear message when ``columns``
    differ from the dataset's expected/established columns."""
    if expected is None:
        return
    expected_std = [sanitize_identifier(c) for c in expected]
    diff = compare_schema(columns, expected_std)
    if not diff.compatible:
        raise SchemaMismatchError(
            f"'{file_name}' is incompatible with dataset '{dataset}': {diff.describe()}. "
            "The file was not combined. Add a column_mapping rule in settings.yaml "
            "or give the file its own dataset."
        )

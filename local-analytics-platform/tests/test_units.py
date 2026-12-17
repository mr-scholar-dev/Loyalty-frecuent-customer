"""Unit tests for reading, standardisation, type inference, validation and config."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from analytics_platform.config import ConfigError, build_settings
from analytics_platform.ingestion.file_reader import FileReadError, is_ignored, read_bytes
from analytics_platform.transformation.schema_mapping import compare_schema, schema_signature
from analytics_platform.transformation.standardization import (
    BOOLEAN, DOUBLE, TIMESTAMP, VARCHAR, cast_series, infer_type, normalize_missing, standardize_column_names,
)
from analytics_platform.validation import quality_checks as qc

FORMATS = ["ISO8601", "%d/%m/%Y", "%m/%d/%Y"]


def test_column_names_standardised_and_unique():
    cols, mapping = standardize_column_names(["Lot No", "lot_no", "Temp (°C)", "1st value", "", "_id"])
    assert cols == ["lot_no", "lot_no_2", "temp_c", "c_1st_value", "column_5", "id"]
    assert mapping["Temp (°C)"] == "temp_c"


def test_read_semicolon_latin1_csv():
    data = "Nombre;Valor\nJosé;1,5\nAna;2\n".encode("latin-1")
    df = read_bytes(data, "x.csv")
    assert list(df.columns) == ["Nombre", "Valor"]
    assert df["Nombre"].tolist() == ["José", "Ana"]


def test_reader_keeps_raw_text():
    df = read_bytes(b"code,qty\n00123,NA\n", "x.csv")
    assert df.iloc[0].tolist() == ["00123", "NA"]


def test_empty_and_unsupported_files():
    with pytest.raises(FileReadError):
        read_bytes(b"", "x.csv")
    with pytest.raises(FileReadError):
        read_bytes(b"abc", "x.json")


def test_ignored_temp_files():
    assert is_ignored(Path("~$book.xlsx")) and is_ignored(Path(".hidden.csv")) and is_ignored(Path("a.csv.part"))
    assert not is_ignored(Path("data.csv"))


def test_normalize_missing_counts_tokens():
    df = pd.DataFrame({"a": [" x ", "NA", "", None]}, dtype=object)
    out, n = normalize_missing(df, ["", "NA"])
    assert out["a"].tolist() == ["x", None, None, None]
    assert n == 2


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["1", "2.5", "-3e2"], DOUBLE),
        (["00123", "00456"], VARCHAR),   # identifiers with leading zeros stay text
        (["yes", "no", "Y"], BOOLEAN),
        (["2026-01-02", "2026-02-03"], TIMESTAMP),
        (["31/12/2026", "15/01/2026"], TIMESTAMP),
        (["a", "b"], VARCHAR),
        ([None, None], VARCHAR),
    ],
)
def test_infer_type(values, expected):
    assert infer_type(pd.Series(values, dtype=object), 0.95, FORMATS).dtype == expected


def test_day_first_format_detected():
    t = infer_type(pd.Series(["31/12/2026", "13/01/2026"], dtype=object), 0.95, FORMATS)
    assert t.date_format == "%d/%m/%Y"


def test_ambiguous_dates_are_noted():
    t = infer_type(pd.Series(["01/02/2026", "03/04/2026"], dtype=object), 0.95, FORMATS)
    assert t.dtype == TIMESTAMP and t.note and "ambiguous" in t.note


def test_cast_reports_invalid_values_instead_of_silently_nulling():
    typed, invalid = cast_series(pd.Series(["1", "x", None], dtype=object), DOUBLE)
    assert typed.iloc[0] == 1.0 and pd.isna(typed.iloc[1]) and pd.isna(typed.iloc[2])
    assert invalid.tolist() == [False, True, False]


def test_schema_signature_order_independent():
    assert schema_signature(["a", "b"]) == schema_signature(["b", "a"])
    diff = compare_schema(["a", "c"], ["a", "b"])
    assert diff.missing == ("b",) and diff.unexpected == ("c",) and not diff.compatible


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"start": [1.0, 5.0, 3.0], "end": [2.0, 4.0, None], "kind": ["a", "z", None],
                         "_source_row": [1, 2, 3]})


def test_quality_checks():
    df = _frame()
    assert [i.source_row for i in qc.check_consistency(df, ("start <= end",))] == [2]
    assert [i.source_row for i in qc.check_allowed_values(df, {"kind": ("a", "b")})] == [2]
    assert [i.source_row for i in qc.check_required(df, ("end",))] == [3]
    r = qc.check_ranges(df, {"start": {"max": 4, "severity": "warning"}})
    assert [(i.source_row, i.severity) for i in r] == [(2, "warning")]
    assert qc.check_consistency(df, ("start < 4",))[0].source_row == 2


def test_invalid_consistency_rule():
    with pytest.raises(ValueError):
        qc.parse_consistency_rule("start <== end")


def test_duplicate_check_flags_later_occurrences():
    df = pd.DataFrame({"a": [1, 1, 2], "_source_row": [1, 2, 3]})
    issues = qc.check_duplicates(df, ())
    assert [i.source_row for i in issues] == [2] and issues[0].severity == "warning"


def test_config_rejects_output_inside_watch_folder(tmp_path):
    with pytest.raises(ConfigError, match="must not be inside watched folder"):
        build_settings({"watch_folders": ["in"], "storage": {"export_dir": "in/exports"}}, tmp_path)


def test_config_rejects_bad_rule(tmp_path):
    with pytest.raises(ConfigError, match="unknown keys"):
        build_settings({"datasets": [{"name": "x", "file_pattern": "*", "colour": 1}]}, tmp_path)
    with pytest.raises(ConfigError, match="needs 'min'"):
        build_settings({"datasets": [{"name": "x", "file_pattern": "*", "ranges": {"a": {}}}]}, tmp_path)


def test_config_hash_changes_with_rules(tmp_path):
    a = build_settings({}, tmp_path)
    b = build_settings({"transformation": {"type_inference_threshold": 0.9}}, tmp_path)
    assert a.config_hash != b.config_hash


def test_packaged_settings_load():
    from analytics_platform import load_settings
    s = load_settings()
    assert s.rule_for("qc_measurements_2026_05.csv").name == "qc_measurements"
    assert s.rule_for("other.csv") is None

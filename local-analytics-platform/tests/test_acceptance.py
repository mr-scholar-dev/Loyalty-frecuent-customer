"""MVP acceptance criteria from the project plan (§11)."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pandas as pd
import pytest

from analytics_platform.demo import create_demo_files
from analytics_platform.ingestion.xlsx import read_xlsx
from analytics_platform.storage.database import Database
from conftest import age, age_all


def _fingerprints(folder: Path) -> dict[str, tuple[bytes, float]]:
    return {p.name: (p.read_bytes(), p.stat().st_mtime) for p in folder.iterdir()}


def test_source_files_remain_unchanged(make_platform, incoming):
    create_demo_files(incoming)
    age_all(incoming)
    before = _fingerprints(incoming)
    ap = make_platform()
    ap.scan()
    ap.export("qc_measurements", "csv")
    assert _fingerprints(incoming) == before
    assert sorted(p.name for p in incoming.iterdir()) == sorted(before)  # nothing written into the source folder


def test_reprocessing_does_not_duplicate_records(make_platform, incoming):
    create_demo_files(incoming)
    age_all(incoming)
    ap = make_platform()
    first = ap.scan()
    counts = ap.status().set_index("dataset")["valid_records"].to_dict()
    second = ap.scan()
    assert set(second["status"]) == {"skipped"}
    shutil.copy(incoming / "qc_measurements_2026_02.csv", incoming / "qc_measurements_copy.csv")
    age(incoming / "qc_measurements_copy.csv")
    third = ap.scan()
    dup = third[third["file_name"] == "qc_measurements_copy.csv"].iloc[0]
    assert dup["status"] == "duplicate"
    assert ap.status().set_index("dataset")["valid_records"].to_dict() == counts
    assert (first["status"] == "ingested").all()


def test_incompatible_schema_is_rejected_with_clear_error(make_platform, incoming):
    rules = [{"name": "lab", "file_pattern": "lab_*", "expected_columns": ["sample_id", "value"]}]
    pd.DataFrame({"sample_id": ["a"], "value": [1.0]}).to_csv(incoming / "lab_1.csv", index=False)
    pd.DataFrame({"sample_id": ["b"], "reading": [2.0]}).to_csv(incoming / "lab_2.csv", index=False)
    age_all(incoming)
    ap = make_platform(datasets=rules)
    res = ap.scan().set_index("file_name")
    assert res.loc["lab_1.csv", "status"] == "ingested"
    assert res.loc["lab_2.csv", "status"] == "rejected"
    msg = res.loc["lab_2.csv", "message"]
    assert "missing columns ['value']" in msg and "unexpected columns ['reading']" in msg
    assert ap.status().set_index("dataset").loc["lab", "valid_records"] == 1


def test_different_structures_are_not_combined_without_rule(make_platform, incoming):
    pd.DataFrame({"a": [1, 2], "b": [3, 4]}).to_csv(incoming / "export_1.csv", index=False)
    pd.DataFrame({"a": [5], "b": [6]}).to_csv(incoming / "export_2.csv", index=False)
    pd.DataFrame({"a": [7], "c": [8]}).to_csv(incoming / "export_3.csv", index=False)
    age_all(incoming)
    ap = make_platform(datasets=[])
    res = ap.scan().set_index("file_name")
    assert res.loc["export_1.csv", "dataset"] == res.loc["export_2.csv", "dataset"]
    assert res.loc["export_3.csv", "dataset"] != res.loc["export_1.csv", "dataset"]
    status = ap.status().set_index("dataset")
    assert status.loc[res.loc["export_1.csv", "dataset"], "valid_records"] == 3


def test_auto_create_disabled_rejects_unmatched_files(make_platform, incoming):
    pd.DataFrame({"a": [1]}).to_csv(incoming / "random.csv", index=False)
    age_all(incoming)
    ap = make_platform(datasets=[], ingestion={"auto_create_datasets": False})
    res = ap.scan().iloc[0]
    assert res["status"] == "rejected" and "matches no dataset rule" in res["message"]


def test_transformations_are_reproducible(make_platform, incoming):
    create_demo_files(incoming)
    age_all(incoming)
    a = make_platform(workspace="ws1")
    b = make_platform(workspace="ws2")
    a.scan()
    b.scan()
    for ds in a.datasets():
        cols = [c for c, _ in a.columns(ds)] + ["_source_row"]
        da = a.load(ds)[cols].reset_index(drop=True)
        db = b.load(ds)[cols].reset_index(drop=True)
        pd.testing.assert_frame_equal(da, db)
    assert a.settings.config_hash == b.settings.config_hash


def test_new_files_are_incorporated_without_restart(make_platform, incoming):
    pd.DataFrame({"x": [1.0, 2.0]}).to_csv(incoming / "m_1.csv", index=False)
    age_all(incoming)
    ap = make_platform(datasets=[])
    ap.scan()
    pd.DataFrame({"x": [3.0]}).to_csv(incoming / "m_2.csv", index=False)
    age(incoming / "m_2.csv")
    res = ap.scan()
    assert (res["status"] == "ingested").sum() == 1
    assert ap.load("m")["x"].tolist() == [1.0, 2.0, 3.0]


def test_monitor_picks_up_new_files(make_platform, incoming):
    ap = make_platform(datasets=[])
    seen: list[str] = []

    async def scenario() -> None:
        ap.start_monitor(interval_seconds=1, on_results=lambda rs: seen.extend(r.status for r in rs))
        await asyncio.sleep(0.2)
        pd.DataFrame({"x": [1.0]}).to_csv(incoming / "live_1.csv", index=False)
        age(incoming / "live_1.csv")
        await asyncio.sleep(1.5)
        ap.stop_monitor()

    asyncio.run(scenario())
    assert "ingested" in seen
    assert ap.monitor is not None and ap.monitor.scan_count >= 2
    assert ap.load("live")["x"].tolist() == [1.0]


def test_failed_processing_does_not_corrupt_existing_data(make_platform, incoming, monkeypatch, tmp_path):
    pd.DataFrame({"x": [1.0, 2.0]}).to_csv(incoming / "f_1.csv", index=False)
    age_all(incoming)
    ap = make_platform(datasets=[])
    ap.scan()
    saved = (tmp_path / "ws" / "analytics.sqlite").read_bytes()
    original_insert = Database.insert_frame

    def failing_insert(self, table, df, dtypes):
        if table.startswith("silver__"):
            raise OSError("disk full (simulated)")
        return original_insert(self, table, df, dtypes)

    monkeypatch.setattr(Database, "insert_frame", failing_insert)
    pd.DataFrame({"x": [3.0]}).to_csv(incoming / "f_2.csv", index=False)
    age(incoming / "f_2.csv")
    res = ap.scan().set_index("file_name")
    assert res.loc["f_2.csv", "status"] == "failed"
    assert "rolled back" in res.loc["f_2.csv", "message"]
    assert ap.load("f")["x"].tolist() == [1.0, 2.0]
    assert ap.db.row_count("bronze__f") == 2  # bronze insert was rolled back too
    assert ap.db.execute("SELECT COUNT(*) FROM quality_issues").fetchone()[0] == 0

    monkeypatch.setattr(Database, "insert_frame", original_insert)
    retry = ap.scan().set_index("file_name")
    assert retry.loc["f_2.csv", "status"] == "ingested"
    assert ap.load("f")["x"].tolist() == [1.0, 2.0, 3.0]
    assert saved != (tmp_path / "ws" / "analytics.sqlite").read_bytes()


def test_database_persists_between_sessions(make_platform, incoming):
    create_demo_files(incoming)
    age_all(incoming)
    ap = make_platform()
    ap.scan()
    before = ap.status()
    ap.close()
    again = make_platform()
    pd.testing.assert_frame_equal(again.status(), before)
    assert set(again.scan()["status"]) == {"skipped"}


def test_quarantine_keeps_failed_records_with_reasons(make_platform, incoming):
    create_demo_files(incoming)
    age_all(incoming)
    ap = make_platform()
    ap.scan()
    report = ap.quality_report("qc_measurements")
    q = report.quarantine
    assert len(q) == 4
    reasons = " | ".join(q["_reasons"])
    for expected in ("required value is missing", "cannot be read as double (seven)",
                     "outside acceptable range", "not in allowed list"):
        assert expected in reasons
    # raw value preserved exactly as in the file
    assert "seven" in q["ph"].tolist()
    # warning-level issue stays in the validated data
    gold = ap.load("qc_measurements")
    assert 7.9 in gold["ph"].round(3).tolist()
    assert gold["_is_duplicate"].sum() == 1
    total = report.summary.loc["Records received", "value"]
    assert total == 32 + 28 + 31


def test_modified_file_replaces_previous_version(make_platform, incoming):
    path = incoming / "v_1.csv"
    pd.DataFrame({"x": [1.0, 2.0]}).to_csv(path, index=False)
    age(path, 120)
    ap = make_platform(datasets=[])
    ap.scan()
    pd.DataFrame({"x": [1.0, 2.0, 5.0]}).to_csv(path, index=False)
    age(path, 60)
    res = ap.scan()
    assert res.iloc[0]["status"] == "ingested"
    assert ap.load("v")["x"].tolist() == [1.0, 2.0, 5.0]
    hist = ap.history()
    assert set(hist["status"]) == {"ingested", "superseded"}
    assert ap.db.row_count("bronze__v") == 5  # raw versions are kept


def test_file_still_being_written_is_deferred(make_platform, incoming):
    pd.DataFrame({"x": [1.0]}).to_csv(incoming / "new_1.csv", index=False)
    ap = make_platform(datasets=[], ingestion={"settle_seconds": 30})
    assert ap.scan().iloc[0]["status"] == "pending"
    assert ap.datasets() == []


def test_unreadable_file_is_rejected_not_crashing(make_platform, incoming):
    (incoming / "broken.xlsx").write_bytes(b"not really excel")
    (incoming / "empty.csv").write_text("")
    age_all(incoming)
    ap = make_platform(datasets=[])
    res = ap.scan()
    assert set(res["status"]) == {"rejected"}
    assert set(ap.scan()["status"]) == {"skipped"}


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_contains_only_validated_records(make_platform, incoming, fmt):
    create_demo_files(incoming)
    age_all(incoming)
    ap = make_platform()
    ap.scan()
    path = ap.export("qc_measurements", fmt, drop_duplicates=True, include_lineage=False)
    df = pd.read_csv(path) if fmt == "csv" else read_xlsx(path.read_bytes())
    assert len(df) == 87 - 1
    assert not any(c.startswith("_") for c in df.columns)

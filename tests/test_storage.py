import pandas as pd

from src.storage import tables
from src.storage.local import LocalStore
from tests.helpers import hours


def store(tmp_path):
    return LocalStore(tmp_path / "raw", tmp_path / "proc", tmp_path / "db" / "aw.sqlite")


def rows(values, offsets=None):
    offsets = offsets or range(len(values))
    return pd.DataFrame({"timestamp_utc": hours(*offsets), "temperature_c": values})


def test_upsert_is_idempotent_and_last_write_wins(tmp_path):
    s = store(tmp_path)
    s.upsert(tables.OBSERVATIONS, rows([1.0, 2.0, 3.0]))
    s.upsert(tables.OBSERVATIONS, rows([1.0, 2.0, 3.0]))          # exact re-run
    assert len(s.read(tables.OBSERVATIONS)) == 3
    s.upsert(tables.OBSERVATIONS, rows([20.0, 40.0], offsets=[1, 3]))  # revise one, add one
    got = s.read(tables.OBSERVATIONS)
    assert got["temperature_c"].tolist() == [1.0, 20.0, 3.0, 40.0]
    assert got["timestamp_utc"].is_monotonic_increasing


def test_timezone_and_booleans_survive_roundtrip(tmp_path):
    s = store(tmp_path)
    df = rows([1.0, 2.0])
    df["precip_assumed_zero"] = [True, False]
    s.upsert(tables.OBSERVATIONS, df)
    got = s.read(tables.OBSERVATIONS)
    assert str(got["timestamp_utc"].dt.tz) == "UTC"
    assert got["precip_assumed_zero"].tolist() == [True, False]


def test_raw_and_processed_tables_live_in_different_folders(tmp_path):
    s = store(tmp_path)
    s.upsert(tables.RAW_OPENMETEO_WEATHER, rows([1.0]))
    s.upsert(tables.FEATURES, rows([1.0]))
    assert (tmp_path / "raw" / "raw_openmeteo_weather.parquet").exists()
    assert (tmp_path / "proc" / "features_hourly.parquet").exists()


def test_reading_a_missing_table_returns_empty(tmp_path):
    assert store(tmp_path).read(tables.FEATURES).empty


def test_run_log_roundtrip_and_replace(tmp_path):
    s = store(tmp_path)
    record = {"run_id": "abc", "started_at_utc": "2026-12-12T00:00:00+00:00",
              "finished_at_utc": "2026-12-12T00:00:05+00:00", "status": "ok",
              "details": {"rows": 3}}
    s.log_run(record)
    s.log_run({**record, "status": "partial"})
    runs = s.read_runs()
    assert len(runs) == 1 and runs.iloc[0]["status"] == "partial"


"""HopsworksStore logic against a FAKE hopsworks module (the real service is not contacted)."""
import sys
import types

import pandas as pd
import pytest

from src.storage import tables
from tests.helpers import hours


class FakeFG:
    def __init__(self, store, kwargs):
        self.kwargs, self.store, self.inserted = kwargs, store, []

    def insert(self, df, write_options=None):
        self.inserted.append((df, write_options))
        self.store.data[self.kwargs["name"]] = df

    def read(self):
        return self.store.data[self.kwargs["name"]]

    def delete(self):
        self.store.deleted.append(self.kwargs["name"])


class FakeFS:
    def __init__(self):
        self.data, self.created, self.deleted = {}, [], []

    def get_or_create_feature_group(self, **kwargs):
        fg = FakeFG(self, kwargs)
        self.created.append(kwargs)
        return fg

    def get_feature_group(self, name, version=1):
        if name not in self.data:
            raise RuntimeError("not found")
        return FakeFG(self, {"name": name})


@pytest.fixture()
def fake_hopsworks(monkeypatch):
    fs = FakeFS()
    login_args = {}
    module = types.ModuleType("hopsworks")

    def login(**kwargs):
        login_args.update(kwargs)
        return types.SimpleNamespace(get_feature_store=lambda: fs)

    module.login = login
    monkeypatch.setitem(sys.modules, "hopsworks", module)
    return fs, login_args


def make(fake, **kwargs):
    from src.storage.hopsworks_store import HopsworksStore
    return HopsworksStore("KEY123", **kwargs)


def sample():
    return pd.DataFrame({
        "timestamp_utc": hours(0, 1),
        "temperature_c": [1.0, 2.0],
    })


def test_login_uses_key_and_optional_project(fake_hopsworks):
    fs, login_args = fake_hopsworks
    make(fake_hopsworks, project="myproj")
    assert login_args == {"api_key_value": "KEY123", "project": "myproj"}


def test_default_does_not_force_a_table_format(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks)
    store.upsert(tables.OBSERVATIONS, sample())
    created = fs.created[0]
    assert "time_travel_format" not in created
    assert created["name"] == "aw_observations_hourly"
    assert created["primary_key"] == ["timestamp_utc"]
    assert created["event_time"] == "timestamp_utc"


def test_configured_table_format_and_job_waiting_are_passed_through(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks, time_travel_format="HUDI", wait_for_job=False)
    store.upsert(tables.FEATURES, sample())
    assert fs.created[0]["time_travel_format"] == "HUDI"
    assert fs.data


def test_insert_waits_for_job_by_default(fake_hopsworks):
    store = make(fake_hopsworks)
    fg = store._get_or_create(tables.FEATURES, sample(), ["timestamp_utc"])
    store.upsert(tables.FEATURES, sample())
    assert fg is not None and store._wait_for_job is True


def test_read_converts_timestamps_to_utc_and_missing_table_is_empty(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks)
    assert store.read(tables.OBSERVATIONS).empty

    fs.data["aw_observations_hourly"] = pd.DataFrame({
        "timestamp_utc": pd.to_datetime(["2026-12-12 00:00:00"]),
        "temperature_c": [1.0],
    })

    got = store.read(tables.OBSERVATIONS)
    assert str(got["timestamp_utc"].dt.tz) == "UTC"


def test_delete_table(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks)
    store.upsert("connection_test", sample(), key=["timestamp_utc"])
    store.delete_table("connection_test")
    assert fs.deleted == ["aw_connection_test"]


def test_raw_upload_uses_fetched_at_for_numeric_precombine(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks, time_travel_format="HUDI")

    frame = pd.DataFrame({
        "timestamp_utc": hours(0, 1),
        "temperature_c": [20.0, 21.0],
        "fetched_at_utc": pd.to_datetime(
            ["2026-12-14T10:00:00Z", "2026-12-14T10:05:00Z"],
            utc=True,
        ),
    })

    store.upsert(tables.RAW_OPENMETEO_WEATHER, frame)

    uploaded = fs.data["aw_raw_openmeteo_weather"]

    assert "precombine_seq" in uploaded.columns
    assert uploaded["precombine_seq"].dtype == "int64"
    assert uploaded["precombine_seq"].is_monotonic_increasing
    assert fs.created[0]["hudi_precombine_key"] == "precombine_seq"


def test_processed_upload_generates_numeric_precombine(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks, time_travel_format="HUDI")

    store.upsert(tables.OBSERVATIONS, sample())

    uploaded = fs.data["aw_observations_hourly"]

    assert uploaded["precombine_seq"].dtype == "int64"
    assert uploaded["precombine_seq"].notna().all()
    assert fs.created[0]["hudi_precombine_key"] == "precombine_seq"


def test_ingestion_runs_do_not_use_precombine(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks)

    store.upsert(
        tables.RUNS,
        pd.DataFrame({"run_id": ["run-001"], "status": ["success"]}),
    )

    uploaded = fs.data["aw_ingestion_runs"]

    assert "precombine_seq" not in uploaded.columns
    assert "hudi_precombine_key" not in fs.created[0]


def test_invalid_fetched_at_is_rejected(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks, time_travel_format="HUDI")

    frame = pd.DataFrame({
        "timestamp_utc": hours(0, 1),
        "temperature_c": [20.0, 21.0],
        "fetched_at_utc": [None, None],
    })

    with pytest.raises(ValueError, match="fetched_at_utc"):
        store.upsert(tables.RAW_OPENMETEO_WEATHER, frame)

    assert not fs.created


def test_boolean_columns_are_native_python_bools_and_preserve_nulls(fake_hopsworks):
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks)

    frame = pd.DataFrame({
        "timestamp_utc": pd.date_range(
            "2026-12-14", periods=3, freq="h", tz="UTC"
        ),
        "ow_precip_assumed_zero": pd.Series(
            [True, False, None], dtype="boolean"
        ),
    })

    store.upsert(tables.OBSERVATIONS, frame)

    uploaded = fs.data["aw_observations_hourly"]
    values = uploaded["ow_precip_assumed_zero"].tolist()

    assert values == [True, False, None]
    assert type(values[0]) is bool
    assert type(values[1]) is bool
    assert values[2] is None


def test_delta_tables_get_no_hudi_precombine_column_or_key(fake_hopsworks):
    """DELTA writes are direct (no Hudi), so the HUDI-only precombine handling must not apply."""
    fs, _ = fake_hopsworks
    store = make(fake_hopsworks, time_travel_format="DELTA")
    store.upsert(tables.RAW_OPENMETEO_WEATHER, pd.DataFrame({
        "timestamp_utc": hours(0, 1), "temperature_c": [20.0, 21.0],
        "fetched_at_utc": pd.to_datetime(["2026-12-14T10:00:00Z"] * 2, utc=True)}))
    assert fs.created[0]["time_travel_format"] == "DELTA"
    assert "hudi_precombine_key" not in fs.created[0]
    assert "precombine_seq" not in fs.data["aw_raw_openmeteo_weather"].columns


def test_library_default_format_also_skips_precombine(fake_hopsworks):
    fs, _ = fake_hopsworks
    make(fake_hopsworks).upsert(tables.FEATURES, sample())
    assert "hudi_precombine_key" not in fs.created[0]
    assert "precombine_seq" not in fs.data["aw_features_hourly"].columns


def test_hudi_behaviour_is_unchanged(fake_hopsworks):
    fs, _ = fake_hopsworks
    make(fake_hopsworks, time_travel_format="HUDI").upsert(tables.FEATURES, sample())
    assert fs.created[0]["hudi_precombine_key"] == "precombine_seq"
    assert fs.data["aw_features_hourly"]["precombine_seq"].dtype == "int64"

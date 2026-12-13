"""End-to-end hourly pipeline against a FAKE network (no real API is contacted)."""
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from src.ingestion.http import HttpClient
from src.pipelines.hourly import run_hourly
from src.storage import tables
from src.storage.local import LocalStore
from src.utils.config import load_config
from tests.fakes import FakeResponse

NOW = datetime(2026, 12, 12, 21, 30, tzinfo=UTC)
HOUR_NOW = pd.Timestamp("2026-12-12 21:00", tz="UTC")


def om_payload(params, names_map=None):
    start, end = date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
    names = params["hourly"].split(",")
    times, cols = [], {n: [] for n in names}
    day = start
    while day <= end:
        for hour in range(24):                       # includes hours that have not happened yet
            times.append(f"{day.isoformat()}T{hour:02d}:00")
            step = (day.toordinal() * 24 + hour) % 17
            for n in names:
                cols[n].append({"precipitation": 0.0, "wind_direction_10m": 200.0,
                                "uv_index": float(max(0, 6 - abs(hour - 12)))}.get(n, 10.0 + step))
        day += timedelta(days=1)
    return {"hourly": {"time": times, **cols}}


class FakeNetwork:
    def __init__(self, fail=(), aqicn_age_days=600):
        self.fail = set(fail)
        self.aqicn_age_days = aqicn_age_days
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        key = ("archive" if "archive-api" in url else "air" if "air-quality-api" in url
               else "ow_weather" if url.endswith("/weather") else "ow_air"
               if url.endswith("/air_pollution") else "aqicn")
        if key in self.fail:
            return FakeResponse(500)
        if key in ("archive", "air"):
            return FakeResponse(200, om_payload(params))
        stamp = int(NOW.timestamp())
        if key == "ow_weather":   # no 'rain' field: the "assumed zero" case
            return FakeResponse(200, {"dt": stamp, "main": {"temp": 12.0, "humidity": 90},
                                      "wind": {"speed": 1.0, "deg": 230}})
        if key == "ow_air":
            return FakeResponse(200, {"list": [{"dt": stamp, "main": {"aqi": 5},
                                                "components": {"pm2_5": 150.0, "pm10": 200.0}}]})
        iso = (NOW - timedelta(days=self.aqicn_age_days)).isoformat(timespec="seconds")
        return FakeResponse(200, {"status": "ok", "data": {
            "aqi": 34, "idx": 11765, "city": {"name": "Lahore US Embassy", "geo": [31.5, 74.3]},
            "iaqi": {"pm25": {"v": 34}}, "time": {"iso": iso}}})


def make(tmp_path, **network_kwargs):
    settings = load_config(env={"OPENWEATHER_API_KEY": "k1234", "AQICN_TOKEN": "t1234"})
    store = LocalStore(tmp_path / "raw", tmp_path / "proc", tmp_path / "aw.sqlite")
    http = HttpClient(session=FakeNetwork(**network_kwargs), sleep=lambda s: None, max_retries=0)
    return settings, store, http


def statuses(result):
    return {s.name: s.status for s in result.statuses}


def test_full_run_produces_clean_hourly_tables(tmp_path):
    settings, store, http = make(tmp_path)
    result = run_hourly(settings, store, http, NOW)

    assert result.status == "ok", (result.status, result.error, result.details)
    assert statuses(result)["aqicn"] == "stale"          # ~600 days old: ignored, not stored
    assert store.read(tables.RAW_AQICN).empty

    obs = store.read(tables.OBSERVATIONS)
    assert obs["timestamp_utc"].max() == HOUR_NOW       # future hours were never stored
    assert (obs["timestamp_utc"].diff().dropna() == pd.Timedelta(hours=1)).all()
    raw_weather = store.read(tables.RAW_OPENMETEO_WEATHER)
    assert raw_weather["timestamp_utc"].max() <= pd.Timestamp(NOW)

    feats = store.read(tables.FEATURES)
    assert {"temperature_c_lag_24h", "pm2_5_roll_std_6h", "hour_sin", "wind_dir_sin"} <= set(
        feats.columns)
    assert feats["us_aqi_source"].iloc[-1] == "open-meteo-air-quality-modelled"
    assert store.read_runs().iloc[0]["status"] == "ok"


def test_rerunning_is_idempotent(tmp_path):
    settings, store, http = make(tmp_path)
    run_hourly(settings, store, http, NOW)
    first = {t: len(store.read(t)) for t in (tables.OBSERVATIONS, tables.FEATURES,
                                             tables.RAW_OPENMETEO_AIR, tables.RAW_OPENWEATHER)}
    run_hourly(settings, store, http, NOW)
    second = {t: len(store.read(t)) for t in first}
    assert first == second
    assert not store.read(tables.OBSERVATIONS)["timestamp_utc"].duplicated().any()


def test_one_failing_source_gives_partial_not_a_crash(tmp_path):
    settings, store, http = make(tmp_path, fail={"ow_weather", "ow_air"})
    result = run_hourly(settings, store, http, NOW)
    assert result.status == "partial"
    assert statuses(result)["openweather"] == "error"
    assert len(store.read(tables.OBSERVATIONS)) > 0


def test_all_sources_failing_is_a_failed_run_that_is_still_logged(tmp_path):
    settings, store, http = make(tmp_path, fail={"archive", "air", "ow_weather", "ow_air", "aqicn"})
    result = run_hourly(settings, store, http, NOW)
    assert result.status == "failed" and result.error
    assert store.read_runs().iloc[0]["status"] == "failed"


def test_fresh_aqicn_station_is_used_when_available(tmp_path):
    settings, store, http = make(tmp_path, aqicn_age_days=0)
    result = run_hourly(settings, store, http, NOW)
    assert statuses(result)["aqicn"] == "ok"
    obs = store.read(tables.OBSERVATIONS)
    assert obs["aqicn_aqi"].iloc[-1] == 34                # kept as its own column ...
    assert obs["us_aqi_source"].iloc[-1] == "open-meteo-air-quality-modelled"  # ... not blended


def test_precipitation_contract_end_to_end_when_open_meteo_weather_is_down(tmp_path):
    """Rules 1-3 of the README data contract, through the whole pipeline."""
    settings, store, http = make(tmp_path, fail={"archive"})
    result = run_hourly(settings, store, http, NOW)

    obs = store.read(tables.OBSERVATIONS).set_index("timestamp_utc")
    feats = store.read(tables.FEATURES).set_index("timestamp_utc")
    last = obs.loc[HOUR_NOW]
    # the only precipitation value is OpenWeather's omitted-field zero -> flagged as assumed
    assert last["precip_mm"] == 0.0 and bool(last["precip_assumed_zero"]) is True
    assert bool(last["ow_precip_assumed_zero"]) is True
    # rule 1: the flag reaches the feature table untouched
    assert bool(feats.loc[HOUR_NOW, "precip_assumed_zero"]) is True
    # rule 2: other hours have no precipitation value; imputation did not invent zeros
    others = obs.drop(index=HOUR_NOW)["precip_mm"]
    assert others.isna().all() and not obs["precip_mm_imputed"].any()
    # rule 3: the share is reported in the run record
    assert result.details["assumed_zero_share_last_24h"] == pytest.approx(1.0)


def test_normal_run_reports_zero_assumed_share_because_precip_is_modelled(tmp_path):
    settings, store, http = make(tmp_path)
    result = run_hourly(settings, store, http, NOW)
    assert result.details["assumed_zero_share_last_24h"] == 0.0

import numpy as np
import pandas as pd

from src.features.fusion import assumed_zero_share, fuse, raw_to_hourly_frames
from src.features.schema import SRC_OM_AIR, SRC_OM_WEATHER, SRC_OPENWEATHER
from src.storage import tables
from tests.helpers import T0, hours

PRIORITY = {"weather": [SRC_OM_WEATHER, SRC_OPENWEATHER],
            "air_quality": [SRC_OM_AIR, SRC_OPENWEATHER]}


def om_weather():
    return pd.DataFrame({
        "temperature_c": [10.0, 11.0, np.nan], "humidity_pct": [50.0] * 3,
        "precip_mm": [0.0, 0.0, 0.0], "wind_speed_ms": [1.0] * 3, "wind_dir_deg": [10.0] * 3,
    }, index=hours(0, 1, 2))


def openweather(flags):
    return pd.DataFrame({
        "temperature_c": [20.0, 21.0], "precip_mm": [0.0, 0.0],
        "precip_assumed_zero": pd.array(flags, dtype="boolean"),
    }, index=hours(2, 3))


def test_priority_fallback_and_source_tags():
    fused = fuse({SRC_OM_WEATHER: om_weather(), SRC_OPENWEATHER: openweather([True, True])},
                 PRIORITY).set_index("timestamp_utc")
    assert fused["temperature_c"].tolist() == [10.0, 11.0, 20.0, 21.0]
    assert fused["temperature_c_source"].tolist() == [SRC_OM_WEATHER] * 2 + [SRC_OPENWEATHER] * 2
    # sources are never averaged: hour 2 has OM = NaN and OW = 20, so exactly 20
    assert fused.loc[T0 + pd.Timedelta(hours=2), "temperature_c"] == 20.0


def test_separate_source_columns_are_kept():
    frames = {SRC_OM_WEATHER: om_weather(), SRC_OPENWEATHER: openweather([True, True])}
    fused = fuse(frames, PRIORITY)
    assert "ow_temperature_c" in fused and "ow_precip_assumed_zero" in fused


def test_assumed_zero_only_when_canonical_value_came_from_openweather_and_field_omitted():
    fused = fuse({SRC_OM_WEATHER: om_weather(), SRC_OPENWEATHER: openweather([True, True])},
                 PRIORITY).set_index("timestamp_utc")
    # hours 0-2: precipitation comes from Open-Meteo (modelled value) -> not an assumed zero,
    # even though OpenWeather had an omitted field at hour 2.
    assert fused["precip_assumed_zero"].tolist() == [False, False, False, True]
    assert fused["ow_precip_assumed_zero"].tolist()[2:] == [True, True]  # carried untouched


def test_confirmed_zero_from_openweather_stays_distinguishable():
    only_ow = {SRC_OPENWEATHER: openweather([False, True])}
    fused = fuse(only_ow, PRIORITY).set_index("timestamp_utc")
    assert fused["precip_mm"].tolist() == [0.0, 0.0]            # both zeros ...
    assert fused["precip_assumed_zero"].tolist() == [False, True]  # ... but only one is assumed


def test_assumed_zero_share():
    df = pd.DataFrame({"precip_mm": [0.0, 0.0, np.nan, 1.0],
                       "precip_assumed_zero": [True, False, False, False]})
    assert assumed_zero_share(df) == 1 / 3   # NaN precipitation is not counted


def test_raw_to_hourly_floors_and_keeps_latest_reading_per_hour():
    raw = {tables.RAW_OPENWEATHER: pd.DataFrame({
        "observed_at_utc": [T0 + pd.Timedelta(minutes=5), T0 + pd.Timedelta(minutes=50)],
        "temperature_c": [1.0, 2.0], "humidity_pct": [50.0, 50.0],
        "precip_mm_1h": [0.0, 0.0], "precip_assumed_zero": [True, True],
        "wind_speed_ms": [1.0, 1.0], "wind_dir_deg": [90.0, 90.0],
        "pm2_5_ugm3": [60.0, 70.0]})}
    frame = raw_to_hourly_frames(raw)[SRC_OPENWEATHER]
    assert len(frame) == 1 and frame.index[0] == T0
    assert frame.loc[T0, "temperature_c"] == 2.0 and frame.loc[T0, "pm2_5"] == 70.0
    assert "precip_mm" in frame   # precip_mm_1h renamed to the canonical name

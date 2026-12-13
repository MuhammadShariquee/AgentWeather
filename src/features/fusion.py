"""Time-align and fuse sources into one record per UTC hour.

Strategy (documented in README):
* Every source is floored to the UTC hour; if a source has several readings in one hour the
  latest one wins.
* Model-facing columns (``temperature_c``, ``us_aqi`` ...) use SOURCE PRIORITY from config: the
  first source with a value is used and recorded in ``<var>_source``. Sources are never averaged
  or silently blended.
* Every source ALSO keeps its own prefixed columns (``ow_*``, ``aqicn_*``) so nothing is lost
  and sources can be compared in EDA and drift monitoring.
* Precipitation data contract: ``ow_precip_assumed_zero`` is carried through untouched, and the
  canonical ``precip_assumed_zero`` is True only when the canonical precipitation value came from
  OpenWeather AND OpenWeather omitted the field (so the zero is an assumption, not a reading).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from src.features.schema import (
    AIR_VARS,
    CANONICAL_VARS,
    OPENWEATHER_AIR_RENAME,
    SRC_AQICN,
    SRC_OM_AIR,
    SRC_OM_WEATHER,
    SRC_OPENWEATHER,
    WEATHER_VARS,
    variable_group,
)
from src.storage import tables


def _hourly(frame: pd.DataFrame, time_column: str) -> pd.DataFrame:
    """Index by UTC hour (latest reading per hour)."""
    out = frame.copy()
    out["_hour"] = pd.to_datetime(out[time_column], utc=True).dt.floor("h")
    out = out.sort_values(time_column).drop_duplicates("_hour", keep="last")
    out = out.set_index("_hour").drop(columns=[time_column])
    out.index.name = "timestamp_utc"
    return out


def raw_to_hourly_frames(raw: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Turn stored raw tables into hourly frames keyed by source name (canonical columns)."""
    frames: dict[str, pd.DataFrame] = {}

    weather = raw.get(tables.RAW_OPENMETEO_WEATHER)
    if weather is not None and len(weather):
        hourly = _hourly(weather, "timestamp_utc")
        frames[SRC_OM_WEATHER] = hourly[[c for c in WEATHER_VARS if c in hourly]]

    air = raw.get(tables.RAW_OPENMETEO_AIR)
    if air is not None and len(air):
        hourly = _hourly(air, "timestamp_utc")
        frames[SRC_OM_AIR] = hourly[[c for c in AIR_VARS if c in hourly]]

    ow = raw.get(tables.RAW_OPENWEATHER)
    if ow is not None and len(ow):
        hourly = _hourly(ow, "observed_at_utc").rename(
            columns={"precip_mm_1h": "precip_mm", **OPENWEATHER_AIR_RENAME}
        )
        keep = [c for c in (*CANONICAL_VARS, "precip_assumed_zero", "aqi_openweather_1_to_5")
                if c in hourly]
        sub = hourly[keep].copy()
        if "precip_assumed_zero" in sub:
            sub["precip_assumed_zero"] = sub["precip_assumed_zero"].astype("boolean")
        frames[SRC_OPENWEATHER] = sub

    aqicn = raw.get(tables.RAW_AQICN)
    if aqicn is not None and len(aqicn):
        hourly = _hourly(aqicn, "timestamp_utc")
        frames[SRC_AQICN] = hourly[[c for c in ("aqi", "iaqi_pm25") if c in hourly]]
    return frames


def fuse(
    frames: Mapping[str, pd.DataFrame],
    priority: Mapping[str, Sequence[str]],
) -> pd.DataFrame:
    present = {name: f for name, f in frames.items() if f is not None and len(f)}
    if not present:
        return pd.DataFrame(columns=["timestamp_utc"])

    index = pd.DatetimeIndex(
        sorted(set().union(*[f.index for f in present.values()])), name="timestamp_utc"
    )
    out = pd.DataFrame(index=index)

    for variable in CANONICAL_VARS:
        values = pd.Series(np.nan, index=index, dtype="float64")
        winners = pd.Series(None, index=index, dtype="object")
        for source in priority[variable_group(variable)]:
            frame = present.get(source)
            if frame is None or variable not in frame:
                continue
            candidate = pd.to_numeric(frame[variable], errors="coerce").reindex(index)
            take = values.isna() & candidate.notna()
            values[take] = candidate[take]
            winners[take] = source
        out[variable] = values
        out[f"{variable}_source"] = winners

    ow = present.get(SRC_OPENWEATHER)
    assumed = pd.Series(False, index=index)
    if ow is not None and "precip_assumed_zero" in ow:
        ow_flag = ow["precip_assumed_zero"].astype("boolean").reindex(index).fillna(False)
        assumed = (out["precip_mm_source"] == SRC_OPENWEATHER) & ow_flag.astype(bool)
    out["precip_assumed_zero"] = assumed.astype(bool)

    if ow is not None:
        for column in ow.columns:
            out[f"ow_{column}"] = ow[column].reindex(index)
    aqicn = present.get(SRC_AQICN)
    if aqicn is not None:
        for column in aqicn.columns:
            out[f"aqicn_{column}"] = aqicn[column].reindex(index)
    return out.reset_index()


def assumed_zero_share(df: pd.DataFrame) -> float | None:
    """Share of non-null canonical precipitation values that are assumed zeros (not readings)."""
    if "precip_mm" not in df or "precip_assumed_zero" not in df:
        return None
    known = df["precip_mm"].notna()
    if not known.any():
        return None
    return float(df.loc[known, "precip_assumed_zero"].astype(bool).mean())

"""Open-Meteo client: historical weather (ERA5 archive) and air quality (CAMS).

Both APIs are keyless. Timestamps are requested in GMT, so they are UTC.

Data-integrity notes
* Air quality here is MODELLED (CAMS), not station-measured. Every row carries ``source`` and
  must never be silently blended with AQICN station readings.
* Wind speed is requested in m/s to match OpenWeather.
* Values may be null (e.g. recent ERA5 days, or air quality before the model archive starts).
  Nulls are preserved, never filled here.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from typing import Any

import pandas as pd

from src.ingestion.http import ApiResponseError, HttpClient

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
SOURCE_WEATHER = "open-meteo-archive"
SOURCE_AIR_QUALITY = "open-meteo-air-quality-modelled"

WEATHER_VARIABLES = [
    "temperature_2m", "relative_humidity_2m", "precipitation",
    "wind_speed_10m", "wind_direction_10m",
]
WEATHER_RENAME = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "humidity_pct",
    "precipitation": "precip_mm",
    "wind_speed_10m": "wind_speed_ms",
    "wind_direction_10m": "wind_dir_deg",
}
AIR_QUALITY_VARIABLES = [
    "us_aqi", "pm2_5", "pm10", "nitrogen_dioxide", "sulphur_dioxide",
    "ozone", "carbon_monoxide", "uv_index",
]


def date_chunks(start: date, end: date, chunk_days: int) -> Iterator[tuple[date, date]]:
    """Inclusive ``(start, end)`` windows of at most ``chunk_days`` days."""
    if end < start:
        raise ValueError("end must not be before start")
    if chunk_days < 1:
        raise ValueError("chunk_days must be >= 1")
    cursor = start
    while cursor <= end:
        window_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor, window_end
        cursor = window_end + timedelta(days=1)


def hourly_to_frame(payload: Any, rename: dict[str, str], source: str) -> pd.DataFrame:
    hourly = payload.get("hourly") if isinstance(payload, dict) else None
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise ApiResponseError("Open-Meteo payload has no hourly.time")
    frame = pd.DataFrame(hourly)
    frame.insert(0, "timestamp_utc", pd.to_datetime(frame.pop("time"), utc=True))
    frame = frame.rename(columns=rename)
    frame["source"] = source
    return frame


class OpenMeteoClient:
    def __init__(
        self, latitude: float, longitude: float, http: HttpClient, chunk_days: int = 90
    ) -> None:
        self._lat = latitude
        self._lon = longitude
        self._http = http
        self._chunk_days = chunk_days

    def _fetch(
        self, url: str, start: date, end: date, variables: Sequence[str],
        rename: dict[str, str], source: str, extra: dict[str, Any] | None = None,
    ) -> pd.DataFrame:
        frames = []
        for window_start, window_end in date_chunks(start, end, self._chunk_days):
            params = {
                "latitude": self._lat,
                "longitude": self._lon,
                "start_date": window_start.isoformat(),
                "end_date": window_end.isoformat(),
                "hourly": ",".join(variables),
                "timezone": "GMT",
                **(extra or {}),
            }
            frames.append(hourly_to_frame(self._http.get_json(url, params), rename, source))
        result = pd.concat(frames, ignore_index=True)
        return result.drop_duplicates("timestamp_utc").sort_values("timestamp_utc").reset_index(
            drop=True
        )

    def historical_weather(
        self, start: date, end: date, variables: Sequence[str] | None = None
    ) -> pd.DataFrame:
        return self._fetch(
            ARCHIVE_URL, start, end, variables or WEATHER_VARIABLES, WEATHER_RENAME,
            SOURCE_WEATHER, extra={"wind_speed_unit": "ms"},
        )

    def air_quality(
        self, start: date, end: date, variables: Sequence[str] | None = None
    ) -> pd.DataFrame:
        return self._fetch(
            AIR_QUALITY_URL, start, end, variables or AIR_QUALITY_VARIABLES, {},
            SOURCE_AIR_QUALITY,
        )

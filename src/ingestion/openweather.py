"""OpenWeather client (live weather).

Endpoints (free plan, no card): ``/data/2.5/weather`` (current), ``/data/2.5/forecast``
(5 days, 3-hourly, includes ``pop`` = probability of precipitation) and
``/data/2.5/air_pollution``. UV index is *not* in these: it needs One Call 3.0, which is a
separate subscription that requires a card (``one_call_uv``). Callers must treat UV from
OpenWeather as optional.

Convention: OpenWeather omits ``rain`` when nothing fell. We then report ``0.0`` and set
``precip_assumed_zero=True`` so the assumption stays visible downstream.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.ingestion.http import ApiResponseError, HttpClient

SOURCE = "openweather"
BASE_URL = "https://api.openweathermap.org"


def _utc(unix_seconds: Any) -> datetime:
    return datetime.fromtimestamp(float(unix_seconds), tz=UTC)


def _need(node: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(node, dict) or key not in node or node[key] is None:
            raise ApiResponseError(f"OpenWeather payload missing '{'.'.join(path)}'")
        node = node[key]
    return node


def _opt(node: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _precip(entry: dict[str, Any], window: str) -> tuple[float, bool]:
    value = _opt(entry, "rain", window)
    snow = _opt(entry, "snow", window)
    if value is None and snow is None:
        return 0.0, True
    return float(value or 0.0) + float(snow or 0.0), False


def parse_current(payload: dict[str, Any]) -> dict[str, Any]:
    precip, assumed = _precip(payload, "1h")
    return {
        "timestamp_utc": _utc(_need(payload, "dt")),
        "source": SOURCE,
        "temperature_c": float(_need(payload, "main", "temp")),
        "humidity_pct": float(_need(payload, "main", "humidity")),
        "pressure_hpa": _opt(payload, "main", "pressure"),
        "wind_speed_ms": float(_need(payload, "wind", "speed")),
        "wind_dir_deg": _opt(payload, "wind", "deg"),
        "wind_gust_ms": _opt(payload, "wind", "gust"),
        "cloud_pct": _opt(payload, "clouds", "all"),
        "precip_mm_1h": precip,
        "precip_assumed_zero": assumed,
    }


def parse_forecast(payload: dict[str, Any]) -> list[dict[str, Any]]:
    entries = _need(payload, "list")
    rows = []
    for entry in entries:
        precip, assumed = _precip(entry, "3h")
        rows.append(
            {
                "timestamp_utc": _utc(_need(entry, "dt")),
                "source": SOURCE,
                "temperature_c": float(_need(entry, "main", "temp")),
                "humidity_pct": float(_need(entry, "main", "humidity")),
                "wind_speed_ms": float(_need(entry, "wind", "speed")),
                "wind_dir_deg": _opt(entry, "wind", "deg"),
                "rain_probability": _opt(entry, "pop"),  # 0..1
                "precip_mm_3h": precip,
                "precip_assumed_zero": assumed,
            }
        )
    return rows


def parse_air_pollution(payload: dict[str, Any]) -> dict[str, Any]:
    entry = _need(payload, "list")[0]
    components = _opt(entry, "components") or {}
    return {
        "timestamp_utc": _utc(_need(entry, "dt")),
        "source": SOURCE,
        "aqi_openweather_1_to_5": _need(entry, "main", "aqi"),  # NOT the US AQI scale
        **{f"{k}_ugm3": v for k, v in components.items()},
    }


def parse_one_call_uv(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp_utc": _utc(_need(payload, "current", "dt")),
        "source": SOURCE,
        "uv_index": float(_need(payload, "current", "uvi")),
    }


class OpenWeatherClient:
    def __init__(self, api_key: str, latitude: float, longitude: float, http: HttpClient) -> None:
        self._key = api_key
        self._lat = latitude
        self._lon = longitude
        self._http = http

    def _params(self, **extra: Any) -> dict[str, Any]:
        return {"lat": self._lat, "lon": self._lon, "appid": self._key, **extra}

    def current(self) -> dict[str, Any]:
        raw = self._http.get_json(f"{BASE_URL}/data/2.5/weather", self._params(units="metric"))
        return parse_current(raw)

    def forecast(self) -> list[dict[str, Any]]:
        raw = self._http.get_json(f"{BASE_URL}/data/2.5/forecast", self._params(units="metric"))
        return parse_forecast(raw)

    def air_pollution(self) -> dict[str, Any]:
        raw = self._http.get_json(f"{BASE_URL}/data/2.5/air_pollution", self._params())
        return parse_air_pollution(raw)

    def one_call_uv(self) -> dict[str, Any]:
        """UV index via One Call 3.0. Raises ApiAuthError (401) if not subscribed."""
        raw = self._http.get_json(
            f"{BASE_URL}/data/3.0/onecall",
            self._params(units="metric", exclude="minutely,hourly,daily,alerts"),
        )
        return parse_one_call_uv(raw)

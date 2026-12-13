"""AQICN / WAQI client (live station-based air quality).

Base URL ``https://api.waqi.info``; token is a query parameter. Endpoints used:
``/search/?keyword=``, ``/feed/@<uid>/``, ``/feed/geo:<lat>;<lon>/`` and
``/map/bounds/?latlng=``.

Notes
* ``aqi`` can be the string ``"-"`` when a station has no current value -> ``None``.
* ``iaqi.*.v`` values are per-pollutant AQI sub-indices, not concentrations.
* Not every station reports every pollutant; absent ones are ``None``.
* Terms of use restrict caching/redistribution and require attribution (see README).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.ingestion.http import (
    ApiAuthError,
    ApiError,
    ApiRateLimitError,
    ApiResponseError,
    HttpClient,
)

SOURCE = "aqicn"
BASE_URL = "https://api.waqi.info"
_POLLUTANTS = {"pm25": "pm25", "pm10": "pm10", "no2": "no2", "so2": "so2", "co": "co", "o3": "o3"}


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _aqi(value: Any) -> int | None:
    number = _num(value)
    return None if number is None else int(number)


def unwrap(payload: Any) -> Any:
    """Return ``payload['data']`` or raise the matching error for ``status != ok``."""
    if not isinstance(payload, dict) or "status" not in payload:
        raise ApiResponseError("AQICN payload has no 'status'")
    if payload["status"] == "ok":
        return payload.get("data")
    message = str(payload.get("data"))[:200]
    lowered = message.lower()
    if "key" in lowered or "token" in lowered:
        raise ApiAuthError(f"AQICN rejected the token: {message}")
    if "quota" in lowered or "limit" in lowered:
        raise ApiRateLimitError(f"AQICN quota: {message}")
    raise ApiError(f"AQICN error: {message}")


def _parse_time(time_node: Any) -> datetime:
    if isinstance(time_node, dict):
        iso = time_node.get("iso")
        if iso:
            try:
                parsed = datetime.fromisoformat(iso)
                if parsed.tzinfo is not None:
                    return parsed.astimezone(UTC)
            except ValueError:
                pass
        stamp, offset = time_node.get("s"), time_node.get("tz")
        if stamp and offset:
            try:
                parsed = datetime.fromisoformat(f"{str(stamp).replace(' ', 'T')}{offset}")
                return parsed.astimezone(UTC)
            except ValueError:
                pass
    raise ApiResponseError("AQICN feed has no usable timestamp")


def parse_feed(payload: Any) -> dict[str, Any]:
    data = unwrap(payload)
    if not isinstance(data, dict):
        raise ApiResponseError("AQICN feed 'data' is not an object")
    iaqi = data.get("iaqi") or {}

    def sub(key: str) -> float | None:
        node = iaqi.get(key)
        return _num(node.get("v")) if isinstance(node, dict) else None

    city = data.get("city") or {}
    geo = city.get("geo") or [None, None]
    row: dict[str, Any] = {
        "timestamp_utc": _parse_time(data.get("time")),
        "source": SOURCE,
        "station_uid": data.get("idx"),
        "station_name": city.get("name"),
        "station_lat": geo[0] if len(geo) > 0 else None,
        "station_lon": geo[1] if len(geo) > 1 else None,
        "aqi": _aqi(data.get("aqi")),
        "dominant_pollutant": data.get("dominentpol"),
        "temperature_c": sub("t"),
        "humidity_pct": sub("h"),
        "pressure_hpa": sub("p"),
        "wind_speed_ms": sub("w"),
        "attributions": [
            a.get("name") for a in data.get("attributions", []) if isinstance(a, dict)
        ],
    }
    for out_name, key in _POLLUTANTS.items():
        row[f"iaqi_{out_name}"] = sub(key)
    return row


def parse_search(payload: Any) -> list[dict[str, Any]]:
    hits = []
    for item in unwrap(payload) or []:
        station = item.get("station") or {}
        time_node = item.get("time") or {}
        vtime = time_node.get("vtime")
        hits.append(
            {
                "uid": item.get("uid"),
                "name": station.get("name"),
                "aqi": _aqi(item.get("aqi")),
                "last_update_utc": (
                    datetime.fromtimestamp(float(vtime), tz=UTC) if vtime is not None else None
                ),
                "geo": station.get("geo"),
            }
        )
    return hits


def _iso_to_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def parse_bounds(payload: Any) -> list[dict[str, Any]]:
    stations = []
    for item in unwrap(payload) or []:
        station = item.get("station") or {}
        stations.append(
            {
                "uid": item.get("uid"),
                "name": station.get("name"),
                "lat": item.get("lat"),
                "lon": item.get("lon"),
                "aqi": _aqi(item.get("aqi")),
                "station_time_raw": station.get("time"),
                "station_time_utc": _iso_to_utc(station.get("time")),
            }
        )
    return stations


class AqicnClient:
    def __init__(self, token: str, http: HttpClient) -> None:
        self._token = token
        self._http = http

    def _get(self, path: str, **params: Any) -> Any:
        return self._http.get_json(f"{BASE_URL}{path}", {"token": self._token, **params})

    def search(self, keyword: str) -> list[dict[str, Any]]:
        return parse_search(self._get("/search/", keyword=keyword))

    def feed_station(self, uid: str | int) -> dict[str, Any]:
        return parse_feed(self._get(f"/feed/@{str(uid).lstrip('@')}/"))

    def feed_city(self, name: str) -> dict[str, Any]:
        """City-name feed, e.g. ``feed/lahore/`` (may map to a different station than search)."""
        return parse_feed(self._get(f"/feed/{name.strip().lower()}/"))

    def feed_geo(self, latitude: float, longitude: float) -> dict[str, Any]:
        return parse_feed(self._get(f"/feed/geo:{latitude};{longitude}/"))

    def stations_in_bounds(
        self, lat_min: float, lon_min: float, lat_max: float, lon_max: float
    ) -> list[dict[str, Any]]:
        latlng = f"{lat_min},{lon_min},{lat_max},{lon_max}"
        return parse_bounds(self._get("/map/bounds/", latlng=latlng))

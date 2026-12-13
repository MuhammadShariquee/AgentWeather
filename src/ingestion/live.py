"""Collect the latest observations from every source.

Each source is fetched independently. A failure in one source is recorded and never stops the
others. Nothing is invented: stale or unavailable sources simply contribute no rows.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from src.features.schema import OPEN_METEO_AIR_RENAME
from src.ingestion.aqicn import AqicnClient
from src.ingestion.http import ApiError, HttpClient
from src.ingestion.openmeteo import OpenMeteoClient
from src.ingestion.openweather import OpenWeatherClient
from src.storage import tables
from src.utils.logging_utils import Redactor, get_logger

log = get_logger("ingestion.live")


@dataclass
class SourceStatus:
    name: str
    status: str  # ok | error | stale | skipped
    rows: int = 0
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LiveResult:
    raw: dict[str, pd.DataFrame] = field(default_factory=dict)
    statuses: list[SourceStatus] = field(default_factory=list)


def _clip_to_now(frame: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Open-Meteo returns hours that have not happened yet; those are not observations."""
    return frame[frame["timestamp_utc"] <= pd.Timestamp(now)].reset_index(drop=True)


def collect_live(settings: Any, http: HttpClient, now: datetime | None = None) -> LiveResult:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    loc = settings.location
    redactor = Redactor(settings.secrets.values())
    fetched_at = pd.Timestamp(now)
    result = LiveResult()

    lookback = int(settings.get("ingestion.lookback_hours", 72))
    start = (now - timedelta(hours=lookback)).date()
    end = now.date()
    chunk = int(settings.get("api.openmeteo_chunk_days", 90))
    open_meteo = OpenMeteoClient(loc.latitude, loc.longitude, http, chunk_days=chunk)

    def attempt(name: str, fn: Any) -> None:
        try:
            fn()
        except ApiError as exc:
            result.statuses.append(SourceStatus(name, "error", detail=redactor.scrub(str(exc))))
            log.warning("source %s failed: %s", name, redactor.scrub(str(exc)))
        except Exception as exc:  # noqa: BLE001 - one source must never stop the others
            message = f"{type(exc).__name__}: {redactor.scrub(str(exc))}"
            result.statuses.append(SourceStatus(name, "error", detail=message))
            log.exception("unexpected error in source %s", name)

    def open_meteo_weather() -> None:
        frame = _clip_to_now(open_meteo.historical_weather(start, end), now)
        frame["fetched_at_utc"] = fetched_at
        result.raw[tables.RAW_OPENMETEO_WEATHER] = frame
        result.statuses.append(SourceStatus("open-meteo-weather", "ok", len(frame)))

    def open_meteo_air() -> None:
        frame = open_meteo.air_quality(start, end).rename(columns=OPEN_METEO_AIR_RENAME)
        frame = _clip_to_now(frame, now)
        frame["fetched_at_utc"] = fetched_at
        result.raw[tables.RAW_OPENMETEO_AIR] = frame
        result.statuses.append(SourceStatus("open-meteo-air-quality", "ok", len(frame)))

    def openweather() -> None:
        key = settings.secrets.openweather_api_key
        if not key:
            result.statuses.append(
                SourceStatus("openweather", "skipped", detail="OPENWEATHER_API_KEY not set"))
            return
        client = OpenWeatherClient(key, loc.latitude, loc.longitude, http)
        row: dict[str, Any] = {}
        problems: list[str] = []
        try:
            current = client.current()
            row.update({k: v for k, v in current.items() if k not in ("timestamp_utc", "source")})
            row["observed_at_utc"] = current["timestamp_utc"]
        except ApiError as exc:
            problems.append(f"current: {redactor.scrub(str(exc))}")
        try:
            air = client.air_pollution()
            row.update({k: v for k, v in air.items() if k not in ("timestamp_utc", "source")})
            row["air_observed_at_utc"] = air["timestamp_utc"]
            row.setdefault("observed_at_utc", air["timestamp_utc"])
        except ApiError as exc:
            problems.append(f"air_pollution: {redactor.scrub(str(exc))}")
        if "observed_at_utc" not in row:
            raise ApiError("; ".join(problems) or "OpenWeather returned nothing")
        row["fetched_at_utc"] = fetched_at
        result.raw[tables.RAW_OPENWEATHER] = pd.DataFrame([row])
        status = "ok" if not problems else "error"
        result.statuses.append(SourceStatus("openweather", status, 1, "; ".join(problems)))

    def aqicn() -> None:
        token = settings.secrets.aqicn_token
        if not token:
            result.statuses.append(SourceStatus("aqicn", "skipped", detail="AQICN_TOKEN not set"))
            return
        uid = loc.aqicn_station or settings.get("ingestion.aqicn_candidate_station")
        if not uid:
            result.statuses.append(SourceStatus("aqicn", "skipped", detail="no station configured"))
            return
        reading = AqicnClient(token, http).feed_station(uid)
        age_min = (now - reading["timestamp_utc"]).total_seconds() / 60
        limit = float(settings.get("ingestion.aqicn_fresh_minutes", 180))
        if age_min > limit:
            result.statuses.append(SourceStatus(
                "aqicn", "stale",
                detail=f"station {uid} last updated {age_min / 1440:.0f} days ago; ignored"))
            return
        frame = pd.DataFrame([{
            "timestamp_utc": reading["timestamp_utc"], "station_uid": reading["station_uid"],
            "station_name": reading["station_name"], "aqi": reading["aqi"],
            "iaqi_pm25": reading["iaqi_pm25"], "fetched_at_utc": fetched_at}])
        result.raw[tables.RAW_AQICN] = frame
        result.statuses.append(SourceStatus("aqicn", "ok", 1))

    attempt("open-meteo-weather", open_meteo_weather)
    attempt("open-meteo-air-quality", open_meteo_air)
    attempt("openweather", openweather)
    attempt("aqicn", aqicn)
    return result

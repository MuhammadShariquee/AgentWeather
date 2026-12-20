"""Configuration loading and validation.

Settings come from ``config.yaml`` (non-secret) plus environment variables / ``.env``
(secrets and the run mode). Everything is validated up front so problems surface at
startup rather than halfway through a pipeline run.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
VALID_MODES = frozenset({"local", "cloud"})


class ConfigError(ValueError):
    """Raised when the configuration is missing, malformed or inconsistent."""


@dataclass(frozen=True)
class Location:
    city: str
    region: str
    country: str
    latitude: float
    longitude: float
    timezone: str
    aqicn_station: str | None = None


@dataclass(frozen=True)
class Secrets:
    """API credentials. Values are hidden from repr so they cannot leak via logging."""

    openweather_api_key: str | None = field(default=None, repr=False)
    aqicn_token: str | None = field(default=None, repr=False)
    groq_api_key: str | None = field(default=None, repr=False)
    hopsworks_api_key: str | None = field(default=None, repr=False)

    def available(self) -> dict[str, bool]:
        """Which credentials are set (never the values themselves)."""
        return {
            "OPENWEATHER_API_KEY": bool(self.openweather_api_key),
            "AQICN_TOKEN": bool(self.aqicn_token),
            "GROQ_API_KEY": bool(self.groq_api_key),
            "HOPSWORKS_API_KEY": bool(self.hopsworks_api_key),
        }

    def values(self) -> list[str]:
        """Non-empty secret values, used by the log redactor."""
        candidates = (
            self.openweather_api_key,
            self.aqicn_token,
            self.groq_api_key,
            self.hopsworks_api_key,
        )
        return [v for v in candidates if v]


@dataclass(frozen=True)
class Settings:
    mode: str
    location: Location
    secrets: Secrets
    raw: Mapping[str, Any]
    root: Path = PROJECT_ROOT
    hopsworks_project: str | None = None

    def get(self, dotted_key: str, default: Any = None) -> Any:
        """Read a nested value from the YAML config, e.g. ``get("drift.psi_threshold")``."""
        node: Any = self.raw
        for part in dotted_key.split("."):
            if not isinstance(node, Mapping) or part not in node:
                return default
            node = node[part]
        return node

    def path(self, key: str) -> Path:
        """Resolve an entry of the ``paths`` section relative to the project root."""
        value = self.get(f"paths.{key}")
        if value is None:
            raise ConfigError(f"Missing paths.{key} in config")
        return (self.root / value).resolve()

    @property
    def is_cloud(self) -> bool:
        return self.mode == "cloud"


def _require(mapping: Mapping[str, Any], key: str, section: str) -> Any:
    if key not in mapping or mapping[key] is None:
        raise ConfigError(f"Missing required config value: {section}.{key}")
    return mapping[key]


def _parse_location(raw: Mapping[str, Any]) -> Location:
    section = raw.get("location")
    if not isinstance(section, Mapping):
        raise ConfigError("Missing 'location' section in config")

    try:
        latitude = float(_require(section, "latitude", "location"))
        longitude = float(_require(section, "longitude", "location"))
    except (TypeError, ValueError) as exc:
        raise ConfigError("location.latitude/longitude must be numbers") from exc
    if not -90 <= latitude <= 90:
        raise ConfigError(f"location.latitude out of range: {latitude}")
    if not -180 <= longitude <= 180:
        raise ConfigError(f"location.longitude out of range: {longitude}")

    timezone = str(_require(section, "timezone", "location"))
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f"Unknown timezone: {timezone}") from exc

    station = section.get("aqicn_station")
    return Location(
        city=str(_require(section, "city", "location")),
        region=str(section.get("region") or ""),
        country=str(section.get("country") or ""),
        latitude=latitude,
        longitude=longitude,
        timezone=timezone,
        aqicn_station=str(station) if station is not None else None,
    )


def _validate_data_section(raw: Mapping[str, Any]) -> None:
    data = raw.get("data") or {}
    horizon = data.get("forecast_horizon_hours", 24)
    if not isinstance(horizon, int) or horizon <= 0:
        raise ConfigError("data.forecast_horizon_hours must be a positive integer")
    threshold = data.get("rain_event_threshold_mm", 0.1)
    if not isinstance(threshold, (int, float)) or threshold < 0:
        raise ConfigError("data.rain_event_threshold_mm must be >= 0")


def load_config(
    path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """Load and validate settings.

    Args:
        path: YAML config path. Defaults to ``$AGENTWEATHER_CONFIG`` or ``config.yaml``.
        env: Environment mapping. Defaults to ``os.environ`` (after loading ``.env``).
            Passing a dict makes this function deterministic for tests.
    """
    if env is None:
        load_dotenv(PROJECT_ROOT / ".env", override=False)
        env = os.environ

    config_path = Path(path or env.get("AGENTWEATHER_CONFIG") or DEFAULT_CONFIG_PATH)
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    if not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {config_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("Config root must be a mapping")

    mode = env.get("AGENTWEATHER_MODE") or (raw.get("project") or {}).get("mode") or "local"
    mode = str(mode).strip().lower()
    if mode not in VALID_MODES:
        raise ConfigError(f"mode must be one of {sorted(VALID_MODES)}, got '{mode}'")

    secrets = Secrets(
        openweather_api_key=env.get("OPENWEATHER_API_KEY") or None,
        aqicn_token=env.get("AQICN_TOKEN") or None,
        groq_api_key=env.get("GROQ_API_KEY") or None,
        hopsworks_api_key=env.get("HOPSWORKS_API_KEY") or None,
    )
    if mode == "cloud" and not secrets.hopsworks_api_key:
        raise ConfigError("Cloud mode requires HOPSWORKS_API_KEY to be set")

    _validate_data_section(raw)
    hopsworks_section = dict(raw.get("hopsworks") or {})
    override_format = (env.get("HOPSWORKS_TIME_TRAVEL_FORMAT") or "").strip().upper()
    if override_format:
        if override_format not in ("HUDI", "DELTA"):
            raise ConfigError("HOPSWORKS_TIME_TRAVEL_FORMAT must be HUDI or DELTA")
        hopsworks_section["time_travel_format"] = override_format
    override_version = (env.get("HOPSWORKS_FG_VERSION") or "").strip()
    if override_version:
        if not override_version.isdigit() or int(override_version) < 1:
            raise ConfigError("HOPSWORKS_FG_VERSION must be a positive integer")
        hopsworks_section["feature_group_version"] = int(override_version)
    raw = {**raw, "hopsworks": hopsworks_section}
    hopsworks_project = (
        env.get("HOPSWORKS_PROJECT") or (raw.get("hopsworks") or {}).get("project_name") or None
    )
    return Settings(
        mode=mode,
        location=_parse_location(raw),
        secrets=secrets,
        raw=raw,
        hopsworks_project=hopsworks_project,
    )

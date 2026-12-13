"""Canonical column names and source identifiers shared by fusion, imputation and features."""
from __future__ import annotations

SRC_OM_WEATHER = "open-meteo-archive"
SRC_OM_AIR = "open-meteo-air-quality-modelled"
SRC_OPENWEATHER = "openweather"
SRC_AQICN = "aqicn"
SRC_IMPUTED = "imputed_interpolation"

WEATHER_VARS = ["temperature_c", "humidity_pct", "precip_mm", "wind_speed_ms", "wind_dir_deg"]
AIR_VARS = ["us_aqi", "pm2_5", "pm10", "no2", "so2", "o3", "co", "uv_index"]
CANONICAL_VARS = WEATHER_VARS + AIR_VARS

# Linearly interpolated across short gaps. Precipitation is NEVER imputed (data contract);
# wind direction is interpolated separately in sin/cos space.
INTERPOLATE_VARS = [v for v in CANONICAL_VARS if v not in ("precip_mm", "wind_dir_deg")]

OPEN_METEO_AIR_RENAME = {
    "nitrogen_dioxide": "no2",
    "sulphur_dioxide": "so2",
    "ozone": "o3",
    "carbon_monoxide": "co",
}
OPENWEATHER_AIR_RENAME = {
    "pm2_5_ugm3": "pm2_5",
    "pm10_ugm3": "pm10",
    "no2_ugm3": "no2",
    "so2_ugm3": "so2",
    "o3_ugm3": "o3",
    "co_ugm3": "co",
}


def variable_group(variable: str) -> str:
    """Priority group (``weather`` or ``air_quality``) a canonical variable belongs to."""
    return "weather" if variable in WEATHER_VARS else "air_quality"

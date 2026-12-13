"""Table names, primary keys and layout shared by every storage backend."""
from __future__ import annotations

RAW_OPENWEATHER = "raw_openweather"
RAW_OPENMETEO_WEATHER = "raw_openmeteo_weather"
RAW_OPENMETEO_AIR = "raw_openmeteo_air_quality"
RAW_AQICN = "raw_aqicn"
OBSERVATIONS = "observations_hourly"
FEATURES = "features_hourly"
RUNS = "ingestion_runs"

RAW_TABLES = [RAW_OPENWEATHER, RAW_OPENMETEO_WEATHER, RAW_OPENMETEO_AIR, RAW_AQICN]

# Writes are upserts on these keys, so re-running a pipeline never creates duplicates.
TABLE_KEYS: dict[str, list[str]] = {
    RAW_OPENWEATHER: ["observed_at_utc"],
    RAW_OPENMETEO_WEATHER: ["timestamp_utc"],
    RAW_OPENMETEO_AIR: ["timestamp_utc"],
    RAW_AQICN: ["timestamp_utc"],
    OBSERVATIONS: ["timestamp_utc"],
    FEATURES: ["timestamp_utc"],
    RUNS: ["run_id"],
}

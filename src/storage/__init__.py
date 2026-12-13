"""Storage backends. ``get_store(settings)`` picks local (Parquet/SQLite) or Hopsworks."""
from __future__ import annotations

from typing import Any

from src.storage.local import LocalStore


def get_store(settings: Any) -> Any:
    if settings.is_cloud:
        from src.storage.hopsworks_store import HopsworksStore

        return HopsworksStore(
            api_key=settings.secrets.hopsworks_api_key or "",
            project=settings.hopsworks_project,
            prefix=str(settings.get("hopsworks.table_prefix", "aw_")),
            version=int(settings.get("hopsworks.feature_group_version", 1)),
            time_travel_format=settings.get("hopsworks.time_travel_format") or None,
            wait_for_job=bool(settings.get("hopsworks.wait_for_job", True)),
        )
    return LocalStore(
        raw_dir=settings.path("data_raw"),
        processed_dir=settings.path("data_processed"),
        sqlite_path=settings.path("sqlite_db"),
    )

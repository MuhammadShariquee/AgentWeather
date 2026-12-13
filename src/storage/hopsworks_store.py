"""Hopsworks Feature Store backend (cloud mode).

STATUS: written against the documented Hopsworks Python API (``hopsworks.login``,
``get_or_create_feature_group``, ``fg.insert``, ``fg.read``). It could NOT be executed in the
build environment (no access to Hopsworks). Run ``python scripts/check_hopsworks.py`` with your
key to verify the round trip before relying on it.
"""
from __future__ import annotations

import json
import time
from collections.abc import Sequence
from typing import Any

import pandas as pd

from src.storage.tables import RUNS, TABLE_KEYS
from src.utils.logging_utils import get_logger

log = get_logger("storage.hopsworks")
TIME_COLUMNS = ("timestamp_utc", "observed_at_utc")


class HopsworksStore:
    name = "hopsworks"

    def __init__(self, api_key: str, project: str | None = None, prefix: str = "aw_",
                 version: int = 1, time_travel_format: str | None = None,
                 wait_for_job: bool = True) -> None:
        import hopsworks  # imported lazily so local mode does not need the package

        kwargs: dict[str, Any] = {"api_key_value": api_key}
        if project:
            kwargs["project"] = project
        self._project = hopsworks.login(**kwargs)
        self._fs = self._project.get_feature_store()
        self._prefix = prefix
        self._version = version
        # None = let the Hopsworks library choose. Hopsworks 5.x defaults to DELTA, which needs an
        # extra library; "HUDI" works from a plain Python client.
        self._time_travel_format = time_travel_format
        self._wait_for_job = wait_for_job
        self._cache: dict[str, Any] = {}

    def _fg_name(self, table: str) -> str:
        return f"{self._prefix}{table}"

    def _event_time(self, df: pd.DataFrame) -> str | None:
        return next((c for c in TIME_COLUMNS if c in df.columns), None)

    def _get_or_create(self, table: str, df: pd.DataFrame, key: Sequence[str]) -> Any:
        if table not in self._cache:
            kwargs: dict[str, Any] = {
                "name": self._fg_name(table),
                "version": self._version,
                "primary_key": list(key),
                "event_time": self._event_time(df),
                "online_enabled": False,
                "description": f"AgentWeather table '{table}' (Lahore)",
            }
            if self._time_travel_format:
                kwargs["time_travel_format"] = self._time_travel_format
            self._cache[table] = self._fs.get_or_create_feature_group(**kwargs)
        return self._cache[table]

    def read(self, table: str) -> pd.DataFrame:
        try:
            fg = self._fs.get_feature_group(self._fg_name(table), version=self._version)
            if fg is None:
                return pd.DataFrame()
            df = fg.read()
        except Exception as exc:  # noqa: BLE001 - a missing group means "no data yet"
            log.info("table %s not readable yet (%s)", table, type(exc).__name__)
            return pd.DataFrame()
        for column in TIME_COLUMNS:
            if column in df.columns:
                df[column] = pd.to_datetime(df[column], utc=True)
        return df

    def upsert(self, table: str, df: pd.DataFrame, key: Sequence[str] | None = None) -> int:
        key = list(key or TABLE_KEYS[table])
        started = time.perf_counter()
        fg = self._get_or_create(table, df, key)
        fg.insert(df, write_options={"wait_for_job": self._wait_for_job})
        log.info("upserted %d rows into %s in %.1fs", len(df), table, time.perf_counter() - started)
        return len(df)

    def delete_table(self, table: str) -> None:
        fg = self._fs.get_feature_group(self._fg_name(table), version=self._version)
        if fg is not None:
            fg.delete()
        self._cache.pop(table, None)

    def log_run(self, record: dict[str, Any]) -> None:
        details = json.dumps(record.get("details", {}), default=str)
        row = pd.DataFrame([{**record, "details": details}])
        self.upsert(RUNS, row, key=["run_id"])

    def read_runs(self, limit: int = 50) -> pd.DataFrame:
        df = self.read(RUNS)
        if df.empty:
            return df
        return df.sort_values("started_at_utc", ascending=False).head(limit)

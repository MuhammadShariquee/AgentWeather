"""Hopsworks Feature Store backend (cloud mode)."""
from __future__ import annotations

import json
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from src.storage.tables import RUNS, TABLE_KEYS
from src.utils.logging_utils import get_logger

log = get_logger("storage.hopsworks")

TIME_COLUMNS = ("timestamp_utc", "observed_at_utc")
TIMESTAMP_DTYPE = "datetime64[us, UTC]"
PRECOMBINE_COLUMN = "precombine_seq"


class HopsworksStore:
    name = "hopsworks"

    def __init__(
        self,
        api_key: str,
        project: str | None = None,
        prefix: str = "aw_",
        version: int = 1,
        time_travel_format: str | None = None,
        wait_for_job: bool = True,
    ) -> None:
        import hopsworks

        kwargs: dict[str, Any] = {"api_key_value": api_key}
        if project:
            kwargs["project"] = project

        self._project = hopsworks.login(**kwargs)
        self._fs = self._project.get_feature_store()
        self._prefix = prefix
        self._version = version
        self._time_travel_format = time_travel_format
        self._wait_for_job = wait_for_job
        self._cache: dict[str, Any] = {}

    def _fg_name(self, table: str) -> str:
        return f"{self._prefix}{table}"

    def _uses_hudi(self) -> bool:
        """Only HUDI tables need the numeric precombine column; DELTA writes do not use it."""
        return (self._time_travel_format or "").upper() == "HUDI"

    def _event_time(self, df: pd.DataFrame) -> str | None:
        return next((c for c in TIME_COLUMNS if c in df.columns), None)

    def _normalize_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        """Normalize timestamps and null-only columns."""
        frame = df.copy()

        for column in TIME_COLUMNS:
            if column in frame.columns:
                frame[column] = (
                    pd.to_datetime(frame[column], utc=True)
                    .astype(TIMESTAMP_DTYPE)
                )

        for column in frame.columns:
            if (
                frame[column].isna().all()
                and frame[column].dtype == "object"
            ):
                frame[column] = frame[column].astype("float64")

        # HSFS/Avro requires native Python bool values, not numpy.bool_.
        for column in frame.columns:
            if pd.api.types.is_bool_dtype(frame[column].dtype):
                values = [
                    None if pd.isna(value) else bool(value)
                    for value in frame[column].tolist()
                ]
                frame[column] = pd.Series(
                    values, index=frame.index, dtype=object
                )

        return frame

    def _add_precombine_seq(
        self, table: str, frame: pd.DataFrame
    ) -> pd.DataFrame:
        """Add numeric Hudi ordering to time-series tables only."""
        if not self._uses_hudi() or table == RUNS or self._event_time(frame) is None:
            return frame

        if PRECOMBINE_COLUMN in frame.columns:
            raise ValueError(
                f"{PRECOMBINE_COLUMN} is reserved for Hopsworks storage"
            )

        if "fetched_at_utc" in frame.columns:
            source = pd.to_datetime(
                frame["fetched_at_utc"], utc=True, errors="coerce"
            )
        else:
            source = pd.Series(
                pd.Timestamp(datetime.now(UTC)),
                index=frame.index,
            )

        if source.isna().any():
            raise ValueError(
                f"{table}: missing or invalid fetched_at_utc values"
            )

        frame[PRECOMBINE_COLUMN] = (
            source.dt.as_unit("us").astype("int64")
        )

        return frame

    def _get_or_create(
        self, table: str, df: pd.DataFrame, key: Sequence[str]
    ) -> Any:
        if table not in self._cache:
            kwargs: dict[str, Any] = {
                "name": self._fg_name(table),
                "version": self._version,
                "primary_key": list(key),
                "event_time": self._event_time(df),
                "online_enabled": False,
                "description": f"AgentWeather table '{table}' (Lahore)",
            }

            if self._uses_hudi() and table != RUNS and self._event_time(df) is not None:
                kwargs["hudi_precombine_key"] = PRECOMBINE_COLUMN

            if self._time_travel_format:
                kwargs["time_travel_format"] = self._time_travel_format

            self._cache[table] = self._fs.get_or_create_feature_group(
                **kwargs
            )

        return self._cache[table]

    def read(self, table: str) -> pd.DataFrame:
        try:
            fg = self._fs.get_feature_group(
                self._fg_name(table),
                version=self._version,
            )

            if fg is None:
                return pd.DataFrame()

            df = fg.read()

        except Exception as exc:  # noqa: BLE001
            log.info(
                "table %s not readable yet (%s)",
                table,
                type(exc).__name__,
            )
            return pd.DataFrame()

        for column in TIME_COLUMNS:
            if column in df.columns:
                df[column] = pd.to_datetime(df[column], utc=True)

        return df

    def upsert(
        self,
        table: str,
        df: pd.DataFrame,
        key: Sequence[str] | None = None,
    ) -> int:
        if df.empty:
            log.info("Skipping empty upload for table %s", table)
            return 0

        key = list(key or TABLE_KEYS[table])
        started = time.perf_counter()

        frame = self._normalize_frame(df)
        frame = self._add_precombine_seq(table, frame)

        for column in TIME_COLUMNS:
            if column in frame.columns:
                log.info(
                    "HOPSWORKS TIMESTAMP DEBUG | table=%s | column=%s "
                    "| dtype=%s | sample=%s",
                    table,
                    column,
                    frame[column].dtype,
                    frame[column].head(3).tolist(),
                )

        fg = self._get_or_create(table, frame, key)

        fg.insert(
            frame,
            write_options={"wait_for_job": self._wait_for_job},
        )

        log.info(
            "upserted %d rows into %s in %.1fs",
            len(frame),
            table,
            time.perf_counter() - started,
        )

        return len(frame)

    def delete_table(self, table: str) -> None:
        fg = self._fs.get_feature_group(
            self._fg_name(table),
            version=self._version,
        )

        if fg is not None:
            fg.delete()

        self._cache.pop(table, None)

    def log_run(self, record: dict[str, Any]) -> None:
        details = json.dumps(record.get("details", {}), default=str)

        row = pd.DataFrame([
            {**record, "details": details}
        ])

        self.upsert(RUNS, row, key=["run_id"])

    def read_runs(self, limit: int = 50) -> pd.DataFrame:
        df = self.read(RUNS)

        if df.empty:
            return df

        return df.sort_values(
            "started_at_utc",
            ascending=False,
        ).head(limit)

"""Hourly pipeline: collect -> store raw -> fuse -> validate -> impute -> features -> store.

Idempotent: every write is an upsert on a primary key, so re-running (or a late/duplicate
GitHub Actions run) never creates duplicate rows.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from src.features.engineering import build_features
from src.features.fusion import assumed_zero_share, fuse, raw_to_hourly_frames
from src.features.imputation import imputation_summary, impute
from src.features.validation import validate
from src.ingestion.http import HttpClient
from src.ingestion.live import SourceStatus, collect_live
from src.storage import tables
from src.utils.logging_utils import get_logger

log = get_logger("pipeline.hourly")
RECENT_HOURS_FOR_REPORT = 24


class NoDataError(ValueError):
    """No raw observations are stored yet, so there is nothing to process."""


@dataclass
class RunResult:
    run_id: str
    status: str  # ok | partial | failed
    statuses: list[SourceStatus]
    rows_written: dict[str, int] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def process(settings: Any, store: Any, now: datetime) -> dict[str, Any]:
    """Build observations + features from ALL stored raw data and write the recent tail."""
    raw = {table: store.read(table) for table in tables.RAW_TABLES}
    fused = fuse(raw_to_hourly_frames(raw), settings.get("fusion.priority"))
    if fused.empty:
        raise NoDataError("no stored raw observations to process (every source failed)")

    hour_now = pd.Timestamp(now).floor("h")
    clean, validation = validate(fused, settings.get("validation.ranges", {}), hour_now)
    imputed = impute(clean, int(settings.get("imputation.max_gap_hours", 3)))
    features = build_features(
        imputed,
        variables=settings.get("features.variables"),
        lags_hours=settings.get("features.lags_hours"),
        rolling_windows_hours=settings.get("features.rolling_windows_hours"),
        diff_hours=settings.get("features.diff_hours"),
    )

    tail_start = hour_now - timedelta(hours=int(settings.get("ingestion.upsert_tail_hours", 72)))
    obs_tail = imputed[imputed["timestamp_utc"] >= tail_start]
    feat_tail = features[features["timestamp_utc"] >= tail_start]
    written = {
        tables.OBSERVATIONS: store.upsert(tables.OBSERVATIONS, obs_tail),
        tables.FEATURES: store.upsert(tables.FEATURES, feat_tail),
    }

    recent = imputed[imputed["timestamp_utc"] > hour_now - timedelta(hours=RECENT_HOURS_FOR_REPORT)]
    latest = imputed["timestamp_utc"].max()
    return {
        "rows_written": written,
        "validation": validation.as_dict(),
        "imputed_last_24h": imputation_summary(recent),
        "assumed_zero_share_last_24h": assumed_zero_share(recent),
        "total_hours_in_table": len(imputed),
        "latest_observation_utc": latest.isoformat(),
        "data_age_minutes": round((pd.Timestamp(now) - latest).total_seconds() / 60, 1),
    }


def run_hourly(
    settings: Any, store: Any, http: HttpClient, now: datetime | None = None
) -> RunResult:
    started = datetime.now(UTC)
    now = (now or started).astimezone(UTC)
    run_id = uuid.uuid4().hex
    live = collect_live(settings, http, now)

    rows_written: dict[str, int] = {}
    for table, frame in live.raw.items():
        if len(frame):
            rows_written[table] = store.upsert(table, frame)

    any_ok = any(s.status == "ok" for s in live.statuses)
    any_error = any(s.status == "error" for s in live.statuses)
    details: dict[str, Any] = {"sources": [s.as_dict() for s in live.statuses]}
    error: str | None = None
    status = "failed" if not any_ok else ("partial" if any_error else "ok")

    try:
        processed = process(settings, store, now)
        rows_written.update(processed.pop("rows_written"))
        details.update(processed)
    except NoDataError as exc:
        log.error("%s", exc)
        error = f"{type(exc).__name__}: {exc}"
        status = "failed"
    except Exception as exc:  # noqa: BLE001 - recorded, then reflected in the exit status
        log.exception("processing failed")
        error = f"{type(exc).__name__}: {exc}"
        status = "failed"

    details["rows_written"] = rows_written
    if error:
        details["error"] = error
    store.log_run({
        "run_id": run_id,
        "started_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(UTC).isoformat(),
        "status": status,
        "details": details,
    })
    return RunResult(run_id, status, live.statuses, rows_written, details, error)

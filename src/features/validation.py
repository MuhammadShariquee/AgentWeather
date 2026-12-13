"""Schema and range validation for hourly observation tables.

Out-of-range values are set to null and counted. They are never clipped or replaced: a
physically impossible reading is treated as missing, not "fixed".
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd


class ValidationError(ValueError):
    """The table is structurally unusable (missing/naive timestamps, missing columns)."""


@dataclass
class ValidationReport:
    rows_in: int = 0
    rows_out: int = 0
    duplicates_dropped: int = 0
    future_rows_dropped: int = 0
    out_of_range: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate(
    df: pd.DataFrame,
    ranges: Mapping[str, Sequence[float]],
    max_timestamp: datetime | pd.Timestamp | None = None,
) -> tuple[pd.DataFrame, ValidationReport]:
    if "timestamp_utc" not in df.columns:
        raise ValidationError("missing required column 'timestamp_utc'")
    ts = pd.to_datetime(df["timestamp_utc"])
    if ts.dt.tz is None:
        raise ValidationError("'timestamp_utc' must be timezone-aware (UTC)")

    report = ValidationReport(rows_in=len(df))
    out = df.assign(timestamp_utc=ts.dt.tz_convert("UTC")).sort_values("timestamp_utc")

    before = len(out)
    out = out.drop_duplicates("timestamp_utc", keep="last")
    report.duplicates_dropped = before - len(out)

    if max_timestamp is not None:
        limit = pd.Timestamp(max_timestamp)
        limit = limit.tz_localize("UTC") if limit.tzinfo is None else limit.tz_convert("UTC")
        before = len(out)
        out = out[out["timestamp_utc"] <= limit]
        report.future_rows_dropped = before - len(out)

    out = out.reset_index(drop=True)
    for variable, (low, high) in ranges.items():
        if variable not in out.columns:
            continue
        values = pd.to_numeric(out[variable], errors="coerce")
        bad = values.notna() & ((values < low) | (values > high))
        if bad.any():
            report.out_of_range[variable] = int(bad.sum())
            out.loc[bad, variable] = float("nan")
            if f"{variable}_source" in out.columns:
                out.loc[bad, f"{variable}_source"] = None
    report.rows_out = len(out)
    return out, report

"""Documented imputation strategy.

* The table is reindexed to a COMPLETE hourly range, so API downtime appears as explicit
  all-null rows (``hour_missing_in_source`` = True) instead of silently missing rows.
* Continuous variables: gaps of at most ``max_gap_hours`` consecutive hours that have a valid value
  on BOTH sides are filled by linear interpolation in time. Longer gaps are left null (no
  partial fill of a long gap, no extrapolation at the edges).
* Wind direction is interpolated in sin/cos space so 359 and 1 degrees average to about 0.
* Precipitation is NEVER imputed: a missing precipitation value stays null, it is not turned
  into zero (data contract).
* Every filled value is flagged in ``<var>_imputed`` and tagged ``imputed_interpolation`` in
  ``<var>_source``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.features.schema import INTERPOLATE_VARS, SRC_IMPUTED


def fill_short_gaps(series: pd.Series, max_gap: int) -> tuple[pd.Series, pd.Series]:
    """Interpolate NaN runs of length <= max_gap that are bounded by values on both sides."""
    is_na = series.isna()
    run_id = (is_na != is_na.shift()).cumsum()
    run_length = is_na.groupby(run_id).transform("sum")
    interpolated = series.interpolate(method="time", limit_area="inside")
    fillable = is_na & (run_length <= max_gap) & interpolated.notna()
    result = series.copy()
    result[fillable] = interpolated[fillable]
    return result, fillable


def impute(df: pd.DataFrame, max_gap_hours: int = 3) -> pd.DataFrame:
    if df.empty:
        return df.copy()
    work = (
        df.sort_values("timestamp_utc")
        .drop_duplicates("timestamp_utc", keep="last")
        .set_index("timestamp_utc")
    )
    full = pd.date_range(work.index.min(), work.index.max(), freq="h", tz="UTC")
    present = work.index
    work = work.reindex(full)
    work.index.name = "timestamp_utc"
    work["hour_missing_in_source"] = ~work.index.isin(present)
    if "precip_assumed_zero" in work:
        work["precip_assumed_zero"] = (
            work["precip_assumed_zero"].astype("boolean").fillna(False).astype(bool)
        )

    for variable in INTERPOLATE_VARS:
        if variable not in work:
            continue
        numeric = pd.to_numeric(work[variable], errors="coerce")
        filled, mask = fill_short_gaps(numeric, max_gap_hours)
        work[variable] = filled
        work[f"{variable}_imputed"] = mask
        if f"{variable}_source" in work:
            work.loc[mask, f"{variable}_source"] = SRC_IMPUTED

    if "wind_dir_deg" in work:
        radians = np.deg2rad(pd.to_numeric(work["wind_dir_deg"], errors="coerce"))
        sin_filled, sin_mask = fill_short_gaps(np.sin(radians), max_gap_hours)
        cos_filled, cos_mask = fill_short_gaps(np.cos(radians), max_gap_hours)
        mask = sin_mask & cos_mask
        angle = np.degrees(np.arctan2(sin_filled, cos_filled)) % 360
        work.loc[mask, "wind_dir_deg"] = angle[mask]
        work["wind_dir_deg_imputed"] = mask
        if "wind_dir_deg_source" in work:
            work.loc[mask, "wind_dir_deg_source"] = SRC_IMPUTED

    if "precip_mm" in work:
        work["precip_mm_imputed"] = False  # explicit: never imputed
    return work.reset_index()


def imputation_summary(df: pd.DataFrame) -> dict[str, int]:
    return {
        column.removesuffix("_imputed"): int(df[column].sum())
        for column in df.columns
        if column.endswith("_imputed") and df[column].any()
    }

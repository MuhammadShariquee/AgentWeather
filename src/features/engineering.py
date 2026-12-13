"""Feature engineering. One code path for live data and historical backfill.

Every feature at time ``t`` is computed from values at or before ``t`` only (lags use
``shift``, rolling windows are trailing). Targets (future values) are NOT created here; that is
Phase 4. The input must be a regular hourly series, which ``impute`` guarantees.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

SMOG_SEASON_MONTHS = {10, 11, 12, 1, 2}


def _cyclical(values: pd.Series, period: int) -> tuple[pd.Series, pd.Series]:
    angle = 2 * np.pi * values / period
    return np.sin(angle), np.cos(angle)


def build_features(
    df: pd.DataFrame,
    variables: Sequence[str],
    lags_hours: Sequence[int] = (1, 3, 6, 24),
    rolling_windows_hours: Sequence[int] = (3, 6, 24),
    diff_hours: Sequence[int] = (1, 3),
) -> pd.DataFrame:
    out = df.sort_values("timestamp_utc").reset_index(drop=True)
    if len(out) > 1:
        steps = out["timestamp_utc"].diff().dropna()
        if not (steps == pd.Timedelta(hours=1)).all():
            raise ValueError("series must be a regular hourly index; run impute() first")

    ts = out["timestamp_utc"]
    out["hour_sin"], out["hour_cos"] = _cyclical(ts.dt.hour, 24)
    out["dow_sin"], out["dow_cos"] = _cyclical(ts.dt.day_of_week, 7)
    out["month_sin"], out["month_cos"] = _cyclical(ts.dt.month - 1, 12)
    out["is_smog_season"] = ts.dt.month.isin(SMOG_SEASON_MONTHS)

    if "wind_dir_deg" in out:
        radians = np.deg2rad(pd.to_numeric(out["wind_dir_deg"], errors="coerce"))
        out["wind_dir_sin"] = np.sin(radians)
        out["wind_dir_cos"] = np.cos(radians)

    new: dict[str, pd.Series] = {}
    for variable in variables:
        if variable not in out:
            continue
        series = pd.to_numeric(out[variable], errors="coerce")
        for lag in lags_hours:
            new[f"{variable}_lag_{lag}h"] = series.shift(lag)
        for window in rolling_windows_hours:
            roll = series.rolling(window, min_periods=max(2, window // 2))
            new[f"{variable}_roll_mean_{window}h"] = roll.mean()
            new[f"{variable}_roll_std_{window}h"] = roll.std()
        for hours in diff_hours:
            new[f"{variable}_diff_{hours}h"] = series - series.shift(hours)
    return pd.concat([out, pd.DataFrame(new)], axis=1)

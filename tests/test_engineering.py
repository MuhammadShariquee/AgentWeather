import numpy as np
import pandas as pd
import pytest

from src.features.engineering import build_features
from tests.helpers import series_frame

VARS = ["temperature_c"]


def build(df):
    return build_features(df, VARS, lags_hours=(1, 3), rolling_windows_hours=(3,), diff_hours=(1,))


def test_lag_and_diff_values():
    out = build(series_frame([1.0, 2.0, 4.0, 8.0, 16.0]))
    assert out["temperature_c_lag_1h"].tolist()[1:] == [1.0, 2.0, 4.0, 8.0]
    assert np.isnan(out["temperature_c_lag_1h"].iloc[0])
    assert out["temperature_c_lag_3h"].iloc[3] == 1.0
    assert out["temperature_c_diff_1h"].tolist()[1:] == [1.0, 2.0, 4.0, 8.0]


def test_no_future_leakage_features_at_t_ignore_later_data():
    values = [float(v) for v in range(30)]
    full = build(series_frame(values))
    for t in (5, 12, 20):
        truncated = build(series_frame(values[: t + 1]))
        altered = build(series_frame(values[: t + 1] + [999.0] * 9))   # different future
        pd.testing.assert_series_equal(full.iloc[t], truncated.iloc[t], check_names=False)
        pd.testing.assert_series_equal(full.iloc[t], altered.iloc[t], check_names=False)


def test_irregular_series_is_rejected():
    df = series_frame([1.0, 2.0, 3.0, 4.0]).drop(index=[1]).reset_index(drop=True)
    with pytest.raises(ValueError, match="regular hourly"):
        build(df)


def test_calendar_and_wind_features():
    df = series_frame([1.0] * 7, wind_dir_deg=[0.0, 0, 0, 0, 0, 0, 90.0])
    out = build(df)
    assert out["hour_sin"].round(6).iloc[[0, 6]].tolist() == [0.0, 1.0]   # 00:00 and 06:00
    assert out["wind_dir_sin"].round(6).iloc[[0, 6]].tolist() == [0.0, 1.0]
    assert out["wind_dir_cos"].round(6).iloc[[0, 6]].tolist() == [1.0, 0.0]
    assert out["is_smog_season"].all()   # December


def test_rolling_features_use_trailing_window_only():
    out = build(series_frame([1.0, 2.0, 3.0, 4.0, 5.0]))
    assert out["temperature_c_roll_mean_3h"].iloc[4] == 4.0   # mean of 3, 4, 5
    assert np.isnan(out["temperature_c_roll_mean_3h"].iloc[0])  # needs min 2 observations

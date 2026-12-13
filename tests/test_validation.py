import pandas as pd
import pytest

from src.features.validation import ValidationError, validate
from tests.helpers import T0, hours

RANGES = {"temperature_c": [-30, 55], "humidity_pct": [0, 100]}


def frame(**cols):
    n = len(next(iter(cols.values())))
    return pd.DataFrame({"timestamp_utc": hours(*range(n)), **cols})


def test_out_of_range_values_become_null_and_are_counted_not_clipped():
    df = frame(temperature_c=[20.0, 99.0, 21.0], humidity_pct=[50.0, 120.0, -5.0],
               temperature_c_source=["a", "a", "a"])
    out, report = validate(df, RANGES)
    assert out["temperature_c"].isna().tolist() == [False, True, False]
    assert out["humidity_pct"].isna().tolist() == [False, True, True]
    assert report.out_of_range == {"temperature_c": 1, "humidity_pct": 2}
    # a nulled value must not keep a source tag
    assert out["temperature_c_source"].isna().tolist() == [False, True, False]


def test_duplicates_dropped_keep_latest_and_future_rows_removed():
    df = pd.DataFrame({
        "timestamp_utc": [T0, T0, T0 + pd.Timedelta(hours=1), T0 + pd.Timedelta(hours=5)],
        "temperature_c": [1.0, 2.0, 3.0, 4.0]})
    out, report = validate(df, RANGES, max_timestamp=T0 + pd.Timedelta(hours=2))
    assert out["temperature_c"].tolist() == [2.0, 3.0]
    assert report.duplicates_dropped == 1 and report.future_rows_dropped == 1


def test_naive_timestamps_and_missing_column_are_rejected():
    naive = pd.DataFrame({"timestamp_utc": pd.to_datetime(["2026-12-12"]), "temperature_c": [1.0]})
    with pytest.raises(ValidationError, match="timezone"):
        validate(naive, RANGES)
    with pytest.raises(ValidationError, match="timestamp_utc"):
        validate(pd.DataFrame({"temperature_c": [1.0]}), RANGES)

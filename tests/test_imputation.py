import numpy as np
import pandas as pd

from src.features.imputation import fill_short_gaps, imputation_summary, impute
from src.features.schema import SRC_IMPUTED
from tests.helpers import NAN, hours, series_frame


def test_short_gap_is_linearly_interpolated_and_flagged():
    df = series_frame([10.0, NAN, NAN, 16.0], temperature_c_source=["a", None, None, "a"])
    out = impute(df, max_gap_hours=3)
    assert out["temperature_c"].tolist() == [10.0, 12.0, 14.0, 16.0]
    assert out["temperature_c_imputed"].tolist() == [False, True, True, False]
    assert out["temperature_c_source"].tolist() == ["a", SRC_IMPUTED, SRC_IMPUTED, "a"]


def test_long_gap_is_not_filled_at_all_not_even_partially():
    out = impute(series_frame([10.0, NAN, NAN, NAN, NAN, 20.0]), max_gap_hours=3)
    assert out["temperature_c"].isna().tolist() == [False, True, True, True, True, False]
    assert not out["temperature_c_imputed"].any()


def test_no_extrapolation_at_the_edges():
    out = impute(series_frame([NAN, 10.0, 12.0, NAN]), max_gap_hours=3)
    assert out["temperature_c"].isna().tolist() == [True, False, False, True]


def test_missing_hours_become_explicit_rows_and_are_filled_when_short():
    df = series_frame([10.0, 11.0, 12.0, 13.0]).drop(index=[1, 2]).reset_index(drop=True)
    out = impute(df, max_gap_hours=3)
    assert len(out) == 4
    assert out["hour_missing_in_source"].tolist() == [False, True, True, False]
    assert out["temperature_c"].round(6).tolist() == [10.0, 11.0, 12.0, 13.0]


def test_precipitation_is_never_imputed_or_turned_into_zero():
    df = series_frame([10.0, 11.0, 12.0, 13.0], precip_mm=[0.5, NAN, NAN, 0.5],
                      precip_assumed_zero=[False, False, False, False])
    out = impute(df, max_gap_hours=3)
    assert out["precip_mm"].isna().tolist() == [False, True, True, False]
    assert not out["precip_mm_imputed"].any()
    assert "precip_mm" not in imputation_summary(out)


def test_assumed_zero_flag_survives_reindexing_as_false_for_missing_hours():
    df = series_frame([1.0, 2.0, 3.0], precip_assumed_zero=[True, True, True])
    df = df.drop(index=[1]).reset_index(drop=True)
    out = impute(df)
    assert out["precip_assumed_zero"].dtype == bool
    assert out["precip_assumed_zero"].tolist() == [True, False, True]


def test_wind_direction_interpolates_around_north_not_through_south():
    df = series_frame([1.0, 1.0, 1.0], wind_dir_deg=[350.0, NAN, 10.0])
    value = impute(df)["wind_dir_deg"].iloc[1]
    assert min(value, 360 - value) < 1.0
    assert not np.isclose(value, 180.0)


def test_fill_short_gaps_helper():
    s = pd.Series([1.0, NAN, 3.0, NAN, NAN, NAN, 7.0], index=hours(*range(7)))
    filled, mask = fill_short_gaps(s, max_gap=2)
    assert filled.iloc[1] == 2.0 and mask.tolist() == [False, True] + [False] * 5

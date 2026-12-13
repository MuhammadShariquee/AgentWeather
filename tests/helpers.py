"""Small builders shared by the Phase 3 tests."""
from __future__ import annotations

import numpy as np
import pandas as pd

T0 = pd.Timestamp("2026-12-12 00:00", tz="UTC")


def hours(*offsets: int) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([T0 + pd.Timedelta(hours=h) for h in offsets], name="timestamp_utc")


def series_frame(values: list[float], **extra) -> pd.DataFrame:
    """Contiguous hourly frame (``timestamp_utc`` column) with a temperature_c column."""
    frame = pd.DataFrame({"timestamp_utc": hours(*range(len(values))), "temperature_c": values})
    for name, column in extra.items():
        frame[name] = column
    return frame


NAN = np.nan

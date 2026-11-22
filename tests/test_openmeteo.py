from datetime import date

import pytest

from src.ingestion.coverage import find_first_available
from src.ingestion.http import ApiError, ApiResponseError, HttpClient
from src.ingestion.openmeteo import OpenMeteoClient, date_chunks, hourly_to_frame
from tests.fakes import FakeResponse, FakeSession

# Hand-written payload shaped like Open-Meteo's documented response (NOT real API output).
WEATHER = {"hourly": {
    "time": ["2024-01-01T00:00", "2024-01-01T01:00"],
    "temperature_2m": [8.1, None], "relative_humidity_2m": [90, 88], "precipitation": [0, 0.2],
    "wind_speed_10m": [1.5, 2.0], "wind_direction_10m": [200, 210]}}


def test_hourly_frame_is_utc_renamed_and_keeps_nulls():
    from src.ingestion.openmeteo import WEATHER_RENAME
    frame = hourly_to_frame(WEATHER, WEATHER_RENAME, "open-meteo-archive")
    assert str(frame["timestamp_utc"].dt.tz) == "UTC"
    assert list(frame.columns[:3]) == ["timestamp_utc", "temperature_c", "humidity_pct"]
    assert frame["temperature_c"].isna().tolist() == [False, True]
    assert (frame["source"] == "open-meteo-archive").all()


def test_missing_hourly_raises():
    with pytest.raises(ApiResponseError):
        hourly_to_frame({"foo": 1}, {}, "x")


def test_date_chunks_cover_range_without_overlap():
    chunks = list(date_chunks(date(2024, 1, 1), date(2024, 1, 10), 4))
    assert chunks == [(date(2024, 1, 1), date(2024, 1, 4)), (date(2024, 1, 5), date(2024, 1, 8)),
                      (date(2024, 1, 9), date(2024, 1, 10))]
    with pytest.raises(ValueError):
        list(date_chunks(date(2024, 1, 2), date(2024, 1, 1), 4))


def test_client_chunks_requests_requests_ms_and_dedupes():
    session = FakeSession(FakeResponse(200, WEATHER))
    client = OpenMeteoClient(31.5, 74.3, HttpClient(session=session), chunk_days=2)
    frame = client.historical_weather(date(2024, 1, 1), date(2024, 1, 4))
    assert len(session.calls) == 2
    assert session.calls[0]["params"]["wind_speed_unit"] == "ms"
    assert session.calls[0]["params"]["timezone"] == "GMT"
    assert len(frame) == 2  # identical timestamps from both chunks de-duplicated


def test_provider_error_reason_is_surfaced():
    session = FakeSession(FakeResponse(400, {"error": True, "reason": "Parameter out of range"}))
    client = OpenMeteoClient(31.5, 74.3, HttpClient(session=session))
    with pytest.raises(ApiError, match="Parameter out of range"):
        client.air_quality(date(2013, 1, 1), date(2013, 1, 2))


@pytest.mark.parametrize("first", [date(2022, 8, 3), date(2013, 6, 1), date(2023, 12, 31)])
def test_find_first_available_bisects_to_exact_date(first):
    found, probes = find_first_available(lambda d: d >= first, date(2013, 1, 1), date(2024, 1, 1))
    assert found == first and probes < 20


def test_find_first_available_edge_cases():
    assert find_first_available(lambda d: False, date(2013, 1, 1), date(2024, 1, 1))[0] is None
    low, high = date(2013, 1, 1), date(2024, 1, 1)
    assert find_first_available(lambda d: True, low, high)[0] == low

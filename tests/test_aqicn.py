from datetime import UTC, datetime

import pytest

from src.ingestion.aqicn import AqicnClient, parse_bounds, parse_feed, parse_search
from src.ingestion.http import (
    ApiAuthError,
    ApiError,
    ApiRateLimitError,
    ApiResponseError,
    HttpClient,
)
from tests.fakes import FakeResponse, FakeSession

# Hand-written payloads shaped like AQICN's documented responses (NOT real API output).
FEED = {"status": "ok", "data": {
    "aqi": 173, "idx": 11765, "dominentpol": "pm25",
    "city": {"name": "Lahore US Embassy", "geo": [31.55, 74.33]},
    "iaqi": {"pm25": {"v": 173}, "pm10": {"v": 90}, "t": {"v": 18.5}, "h": {"v": 71}},
    "time": {"s": "2026-11-21 20:00:00", "tz": "+05:00", "iso": "2026-11-21T20:00:00+05:00"},
    "attributions": [{"name": "U.S. Department of State"}]}}


def test_parse_feed_converts_to_utc_and_keeps_missing_pollutants_none():
    row = parse_feed(FEED)
    assert row["timestamp_utc"] == datetime(2026, 11, 21, 15, 0, tzinfo=UTC)
    assert row["aqi"] == 173 and row["iaqi_pm25"] == 173
    assert row["iaqi_no2"] is None and row["iaqi_o3"] is None
    assert row["temperature_c"] == 18.5 and row["station_uid"] == 11765


def test_dash_aqi_becomes_none():
    payload = {"status": "ok", "data": {**FEED["data"], "aqi": "-"}}
    assert parse_feed(payload)["aqi"] is None


def test_timestamp_falls_back_to_s_plus_tz():
    data = {**FEED["data"], "time": {"s": "2026-11-21 20:00:00", "tz": "+05:00"}}
    row = parse_feed({"status": "ok", "data": data})
    assert row["timestamp_utc"] == datetime(2026, 11, 21, 15, 0, tzinfo=UTC)


def test_missing_timestamp_raises():
    with pytest.raises(ApiResponseError):
        parse_feed({"status": "ok", "data": {**FEED["data"], "time": {}}})


@pytest.mark.parametrize("message,exc", [
    ("Invalid key", ApiAuthError),
    ("Over quota", ApiRateLimitError),
    ("Unknown station", ApiError),
])
def test_error_status_maps_to_exception(message, exc):
    with pytest.raises(exc):
        parse_feed({"status": "error", "data": message})


def test_parse_search_and_bounds():
    search = {"status": "ok", "data": [{"uid": 1, "aqi": "150", "time": {"vtime": 1700000000},
                                        "station": {"name": "A", "geo": [1, 2]}},
                                       {"uid": 2, "aqi": "-", "station": {"name": "B"}}]}
    hits = parse_search(search)
    assert hits[0]["aqi"] == 150 and hits[0]["last_update_utc"].year == 2023
    assert hits[1]["aqi"] is None and hits[1]["last_update_utc"] is None
    bounds = parse_bounds({"status": "ok", "data": [
        {"uid": 3, "lat": 31.5, "lon": 74.3, "aqi": "88", "station": {"name": "C", "time": "x"}}]})
    assert bounds[0]["aqi"] == 88 and bounds[0]["lat"] == 31.5


def test_client_requests_station_feed_with_token():
    session = FakeSession(FakeResponse(200, FEED))
    client = AqicnClient("TOK", HttpClient(session=session))
    client.feed_station("@11765")
    call = session.calls[0]
    assert call["url"] == "https://api.waqi.info/feed/@11765/"
    assert call["params"] == {"token": "TOK"}


def test_bounds_parses_station_time_to_utc():
    payload = {"status": "ok", "data": [
        {"uid": 3, "lat": 31.5, "lon": 74.3, "aqi": "88",
         "station": {"name": "C", "time": "2026-12-07T16:00:00+05:00"}},
        {"uid": 4, "lat": 31.6, "lon": 74.4, "aqi": "-", "station": {"name": "D", "time": "bad"}}]}
    first, second = parse_bounds(payload)
    assert first["station_time_utc"] == datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    assert second["station_time_utc"] is None


def test_city_feed_uses_lowercase_name_path():
    session = FakeSession(FakeResponse(200, FEED))
    AqicnClient("TOK", HttpClient(session=session)).feed_city(" Lahore ")
    assert session.calls[0]["url"] == "https://api.waqi.info/feed/lahore/"

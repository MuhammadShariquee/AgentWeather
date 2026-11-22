from datetime import UTC, datetime

import pytest

from src.ingestion.http import ApiAuthError, ApiResponseError, HttpClient
from src.ingestion.openweather import (
    OpenWeatherClient,
    parse_air_pollution,
    parse_current,
    parse_forecast,
    parse_one_call_uv,
)
from tests.fakes import FakeResponse, FakeSession

# Hand-written payloads shaped like OpenWeather's documented responses (NOT real API output).
CURRENT = {"dt": 1700000000, "main": {"temp": 21.5, "humidity": 60, "pressure": 1012},
           "wind": {"speed": 3.2, "deg": 270, "gust": 5.1}, "clouds": {"all": 40},
           "rain": {"1h": 0.4}}


def test_parse_current_with_rain():
    row = parse_current(CURRENT)
    assert row["timestamp_utc"] == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert row["temperature_c"] == 21.5 and row["wind_dir_deg"] == 270
    assert row["precip_mm_1h"] == 0.4 and row["precip_assumed_zero"] is False


def test_missing_rain_key_is_zero_but_flagged():
    payload = {k: v for k, v in CURRENT.items() if k != "rain"}
    row = parse_current(payload)
    assert row["precip_mm_1h"] == 0.0 and row["precip_assumed_zero"] is True


def test_missing_required_field_raises():
    with pytest.raises(ApiResponseError, match="main.temp"):
        parse_current({"dt": 1, "main": {"humidity": 50}, "wind": {"speed": 1}})


def test_parse_forecast_keeps_pop_and_flags_assumed_zero():
    payload = {"list": [
        {"dt": 1700000000, "main": {"temp": 20, "humidity": 50}, "wind": {"speed": 2, "deg": 10},
         "pop": 0.8, "rain": {"3h": 1.5}},
        {"dt": 1700010800, "main": {"temp": 19, "humidity": 55}, "wind": {"speed": 2}, "pop": 0},
    ]}
    rows = parse_forecast(payload)
    assert [r["rain_probability"] for r in rows] == [0.8, 0]
    assert rows[0]["precip_mm_3h"] == 1.5 and rows[1]["precip_assumed_zero"] is True
    assert rows[1]["wind_dir_deg"] is None


def test_parse_air_pollution_uses_openweather_scale_name():
    payload = {"list": [{"dt": 1700000000, "main": {"aqi": 4}, "components": {"pm2_5": 55.1}}]}
    row = parse_air_pollution(payload)
    assert row["aqi_openweather_1_to_5"] == 4 and row["pm2_5_ugm3"] == 55.1


def test_parse_one_call_uv():
    assert parse_one_call_uv({"current": {"dt": 1700000000, "uvi": 6.3}})["uv_index"] == 6.3


def test_client_builds_expected_request():
    session = FakeSession(FakeResponse(200, CURRENT))
    client = OpenWeatherClient("KEY123", 31.5, 74.3, HttpClient(session=session))
    client.current()
    call = session.calls[0]
    assert call["url"].endswith("/data/2.5/weather")
    assert call["params"]["units"] == "metric" and call["params"]["lat"] == 31.5


def test_one_call_unsubscribed_surfaces_auth_error():
    session = FakeSession(FakeResponse(401, {"cod": 401, "message": "Invalid API key"}))
    client = OpenWeatherClient("KEY123", 31.5, 74.3, HttpClient(session=session))
    with pytest.raises(ApiAuthError):
        client.one_call_uv()

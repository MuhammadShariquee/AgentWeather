import pytest
import requests

from src.ingestion.http import (
    ApiAuthError,
    ApiError,
    ApiRateLimitError,
    ApiResponseError,
    ApiUnavailableError,
    HttpClient,
)
from tests.fakes import FakeResponse, FakeSession

URL = "https://api.example.com/data"


def client(session, **kw):
    sleeps: list[float] = []
    kw.setdefault("max_retries", 2)
    c = HttpClient(session=session, sleep=sleeps.append, backoff_seconds=2, **kw)
    return c, sleeps


def test_success_returns_json_and_passes_timeout():
    s = FakeSession(FakeResponse(200, {"ok": 1}))
    c, _ = client(s, timeout=7)
    assert c.get_json(URL, {"a": 1}) == {"ok": 1}
    assert s.calls[0]["timeout"] == 7


def test_auth_error_is_not_retried():
    s = FakeSession(FakeResponse(401, {"message": "Invalid API key"}))
    c, _ = client(s)
    with pytest.raises(ApiAuthError, match="Invalid API key"):
        c.get_json(URL)
    assert len(s.calls) == 1


def test_server_errors_retry_with_exponential_backoff_then_succeed():
    s = FakeSession(FakeResponse(500), FakeResponse(503), FakeResponse(200, {"ok": 1}))
    c, sleeps = client(s)
    assert c.get_json(URL) == {"ok": 1}
    assert sleeps == [2, 4]


def test_persistent_server_error_raises_after_all_attempts():
    s = FakeSession(FakeResponse(500))
    c, _ = client(s, max_retries=2)
    with pytest.raises(ApiUnavailableError):
        c.get_json(URL)
    assert len(s.calls) == 3


def test_rate_limit_honours_retry_after():
    s = FakeSession(FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(200, {"ok": 1}))
    c, sleeps = client(s)
    assert c.get_json(URL) == {"ok": 1}
    assert sleeps == [7]


def test_persistent_rate_limit_raises():
    s = FakeSession(FakeResponse(429))
    c, _ = client(s, max_retries=1)
    with pytest.raises(ApiRateLimitError):
        c.get_json(URL)


def test_timeout_and_connection_errors_are_retried():
    s = FakeSession(
        requests.Timeout("t"), requests.ConnectionError("c"), FakeResponse(200, {"a": 1})
    )
    c, _ = client(s)
    assert c.get_json(URL) == {"a": 1}


def test_exhausted_timeouts_raise_unavailable():
    s = FakeSession(requests.Timeout("t"))
    c, _ = client(s, max_retries=1)
    with pytest.raises(ApiUnavailableError):
        c.get_json(URL)


def test_invalid_json_raises_response_error():
    s = FakeSession(FakeResponse(200, raw_text="<html>not json</html>"))
    c, _ = client(s)
    with pytest.raises(ApiResponseError):
        c.get_json(URL)


def test_client_error_includes_provider_reason_and_is_not_retried():
    s = FakeSession(FakeResponse(400, {"error": True, "reason": "Date out of range"}))
    c, _ = client(s)
    with pytest.raises(ApiError, match="Date out of range") as info:
        c.get_json(URL)
    assert info.value.status == 400 and len(s.calls) == 1


def test_secrets_never_appear_in_exceptions():
    s = FakeSession(FakeResponse(401, {"message": "bad key sk-live-12345"}))
    c, _ = client(s, secrets=["sk-live-12345"])
    with pytest.raises(ApiAuthError) as info:
        c.get_json(URL, {"appid": "sk-live-12345"})
    assert "sk-live-12345" not in str(info.value)

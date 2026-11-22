"""Shared HTTP layer for all API clients.

Responsibilities: timeouts, retries with exponential backoff, ``Retry-After`` handling,
a small exception hierarchy, and guaranteed secret-free error messages.

Credentials travel in query parameters, so exceptions never include the query string or the
raw ``requests`` exception text (which embeds the full URL).
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import requests

from src.utils.logging_utils import Redactor, get_logger

log = get_logger("ingestion.http")
MAX_RETRY_AFTER_SECONDS = 60.0


class ApiError(Exception):
    """Base class. ``status`` is the HTTP status when there was one."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ApiAuthError(ApiError):
    """Invalid/missing credentials or an endpoint the plan does not include (401/403)."""


class ApiRateLimitError(ApiError):
    """HTTP 429 (or a provider quota message) that persisted after retries."""


class ApiUnavailableError(ApiError):
    """Timeouts, connection failures or 5xx responses that persisted after retries."""


class ApiResponseError(ApiError):
    """HTTP 200 but the payload is not valid JSON or lacks required fields."""


class HttpClient:
    def __init__(
        self,
        timeout: float = 20.0,
        max_retries: int = 3,
        backoff_seconds: float = 2.0,
        session: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
        secrets: Iterable[str] = (),
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.session = session or requests.Session()
        self._sleep = sleep
        self._redactor = Redactor(secrets)

    @classmethod
    def from_settings(cls, settings: Any, **overrides: Any) -> HttpClient:
        kwargs: dict[str, Any] = {
            "timeout": float(settings.get("api.timeout_seconds", 20)),
            "max_retries": int(settings.get("api.max_retries", 3)),
            "backoff_seconds": float(settings.get("api.backoff_seconds", 2)),
            "secrets": settings.secrets.values(),
        }
        kwargs.update(overrides)
        return cls(**kwargs)

    def _safe(self, text: str) -> str:
        return self._redactor.scrub(text)

    def _reason(self, response: Any) -> str:
        """Best-effort short explanation from an error body (never the request URL)."""
        try:
            body = response.json()
        except ValueError:
            return ""
        if isinstance(body, Mapping):
            for key in ("reason", "message", "error", "data"):
                value = body.get(key)
                if isinstance(value, str) and value:
                    return self._safe(value)[:200]
        return ""

    def _pause(self, attempt: int, attempts: int, retry_after: float | None = None) -> None:
        if attempt >= attempts - 1:
            return
        delay = retry_after if retry_after is not None else self.backoff_seconds * (2**attempt)
        self._sleep(min(delay, MAX_RETRY_AFTER_SECONDS))

    def get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        """GET ``url`` and return decoded JSON, retrying transient failures."""
        attempts = self.max_retries + 1
        last_error: ApiError | None = None

        for attempt in range(attempts):
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_error = ApiUnavailableError(f"{type(exc).__name__} calling {url}")
                log.warning("attempt %d/%d failed: %s", attempt + 1, attempts, last_error)
                self._pause(attempt, attempts)
                continue

            status = response.status_code
            if status == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise ApiResponseError(f"Invalid JSON from {url}", status) from exc
            if status in (401, 403):
                raise ApiAuthError(
                    f"HTTP {status} from {url}: {self._reason(response) or 'unauthorized'}",
                    status,
                )
            if status == 429:
                retry_after = None
                header = (getattr(response, "headers", None) or {}).get("Retry-After")
                if header is not None:
                    try:
                        retry_after = float(header)
                    except ValueError:
                        retry_after = None
                last_error = ApiRateLimitError(f"HTTP 429 from {url}", status)
                log.warning("rate limited (attempt %d/%d)", attempt + 1, attempts)
                self._pause(attempt, attempts, retry_after)
                continue
            if status >= 500:
                last_error = ApiUnavailableError(f"HTTP {status} from {url}", status)
                log.warning("server error %d (attempt %d/%d)", status, attempt + 1, attempts)
                self._pause(attempt, attempts)
                continue

            message = f"HTTP {status} from {url}: {self._reason(response)}"
            raise ApiError(message.rstrip(": "), status)

        assert last_error is not None
        raise last_error

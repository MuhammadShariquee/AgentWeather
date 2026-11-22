"""Fake HTTP layer for offline tests. Nothing here talks to a real API."""
from __future__ import annotations

import json as jsonlib
from typing import Any


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, headers: dict | None = None,
                 raw_text: str | None = None) -> None:
        self.status_code = status
        self._body = body
        self._raw = raw_text
        self.headers = headers or {}

    def json(self) -> Any:
        if self._raw is not None:
            return jsonlib.loads(self._raw)
        return self._body


class FakeSession:
    """Returns queued responses (or raises queued exceptions) and records calls."""

    def __init__(self, *queue: Any) -> None:
        self.queue = list(queue)
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, params: Any = None, timeout: Any = None) -> FakeResponse:
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return item

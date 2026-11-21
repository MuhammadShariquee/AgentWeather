"""Structured logging with secret redaction.

Two guarantees:
* Known secret values and ``key=value`` credentials in URLs are masked in every log line,
  including exception tracebacks (``requests`` errors often embed the full URL).
* Output can be plain text (development) or JSON lines (machine-readable logs).
"""
from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

ROOT_LOGGER_NAME = "agentweather"
MASK = "***"

_CREDENTIAL_PARAM = re.compile(
    r"(?i)\b(appid|api_key|apikey|access_token|token|key)=([^&\s\"']+)"
)
_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys() | {"message", "asctime"}
)


class Redactor:
    """Masks secrets in text."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Longest first so a secret that contains another is fully masked.
        self._secrets = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)

    def scrub(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, MASK)
        return _CREDENTIAL_PARAM.sub(rf"\1={MASK}", text)


class _TextFormatter(logging.Formatter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redactor.scrub(super().format(record))


class _JsonFormatter(logging.Formatter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return self._redactor.scrub(json.dumps(payload, default=str))


def setup_logging(
    level: str = "INFO",
    json_logs: bool = False,
    log_file: str | Path | None = None,
    secrets: Iterable[str] = (),
    stream: IO[str] | None = None,
) -> logging.Logger:
    """Configure the ``agentweather`` logger. Safe to call repeatedly."""
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    redactor = Redactor(secrets)
    formatter: logging.Formatter = (
        _JsonFormatter(redactor) if json_logs else _TextFormatter(redactor)
    )

    handlers: list[logging.Handler] = [logging.StreamHandler(stream or sys.stderr)]
    if log_file:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger, e.g. ``get_logger("ingestion.openweather")``."""
    return logging.getLogger(f"{ROOT_LOGGER_NAME}.{name}")

"""Logging with a redaction filter: secrets and passenger identifiers never reach log output."""

from __future__ import annotations

import logging
import re

from app.config import Settings, get_settings
from app.security.privacy import redact

_KEYS = re.compile(r"(?i)(api[-_ ]?subscription[-_ ]?key|authorization|bearer|sarvam_api_key|novita_api_key|anthropic_api_key)(\W+)\S+")


class AccessLogFilter(logging.Filter):
    """Uvicorn access lines keep method, path and status, but not the client address or the query string."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            _, method, path, version, status = record.args
            record.args = ("-", method, str(path).split("?", 1)[0], version, status)
        return True


class RedactingFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self._secrets: tuple[str, ...] = ()

    def set_secret(self, value: str | None) -> None:
        self.set_secrets([value])

    def set_secrets(self, values) -> None:
        self._secrets = tuple(value for value in values if value and len(value) >= 8)

    def redact(self, msg: str) -> str:
        for secret in self._secrets:
            msg = msg.replace(secret, "[REDACTED]")
        return redact(_KEYS.sub(r"\1\2[REDACTED]", msg))

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = self.redact(record.getMessage()), ()
        if record.exc_info:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self.redact(record.stack_info)
        return True


_filter = RedactingFilter()
_access_filter = AccessLogFilter()


def configure_logging(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    _filter.set_secrets([value.get_secret_value() for value in
                        (settings.sarvam_api_key, settings.anthropic_api_key, settings.novita_api_key, settings.proxy_shared_secret,
                         settings.youtube_api_key) if value]
                       + [settings.database_url])
    root = logging.getLogger()
    if not any(isinstance(h, logging.StreamHandler) and getattr(h, "_dy", False) for h in root.handlers):
        handler = logging.StreamHandler()
        handler._dy = True  # type: ignore[attr-defined]
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(_filter)
        root.addHandler(handler)
    root.setLevel(settings.log_level.upper())
    # Never let HTTP client libraries log request headers.
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    for h in root.handlers:
        if _filter not in h.filters:
            h.addFilter(_filter)
    # Uvicorn has its own handlers, which would otherwise print tracebacks and client addresses unfiltered.
    logging.getLogger("uvicorn.access").addFilter(_access_filter)
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.addFilter(_filter)
        for h in logger.handlers:
            h.addFilter(_filter)

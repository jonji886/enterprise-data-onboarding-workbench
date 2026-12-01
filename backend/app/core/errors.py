from __future__ import annotations

import logging
import re
from typing import Any


class ApiError(Exception):
    """Transport-level error carrying a stable machine code."""

    def __init__(self, code: str, message: str, status_code: int = 400, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class RuleSandboxError(Exception):
    pass


class ValidationRuleError(Exception):
    pass


class AiUnavailableError(Exception):
    pass


_SENSITIVE_PATTERNS = re.compile(r"(api[_-]?key|authorization|password|secret|token)", re.IGNORECASE)


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if _SENSITIVE_PATTERNS.search(msg):
            record.msg = _SENSITIVE_PATTERNS.sub("[redacted]", msg)
            record.args = ()
        return True


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler.addFilter(SecretFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

"""Structured JSON logging with audit context and redaction."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from fme_mcp.core.config import settings
from fme_mcp.security.redaction import redaction_engine


class JSONFormatter(logging.Formatter):
    """Formats log records as single-line redacted JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        log_obj: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redaction_engine.redact_text(record.getMessage()),
        }
        audit_id = getattr(record, "audit_id", None)
        if audit_id is not None:
            log_obj["audit_id"] = str(audit_id)
        principal = getattr(record, "principal", None)
        if principal is not None:
            log_obj["principal"] = redaction_engine.redact_text(str(principal))
        if record.exc_info:
            log_obj["exception"] = redaction_engine.redact_text(
                self.formatException(record.exc_info)
            )
        return json.dumps(log_obj)


def get_logger(name: str = "fme-mcp") -> logging.Logger:
    """Retrieve a configured JSON logger."""
    logger = logging.getLogger(name)
    logger.propagate = False
    level_name = (settings.log_level or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    if not isinstance(level, int):
        level = logging.INFO
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
    return logger

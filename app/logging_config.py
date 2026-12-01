import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional


class JsonFormatter(logging.Formatter):
    """Format log records as single-line structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra_fields = getattr(record, "structured", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        return json.dumps(payload, default=str)


def get_structured_logger(name: str = "customer_support") -> logging.Logger:
    """Return a logger configured with structured JSON formatting."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def log_event(
    logger: logging.Logger,
    event_type: str,
    status: str,
    request_id: Optional[str] = None,
    customer_id: Optional[int] = None,
    thread_id: Optional[str] = None,
    latency_ms: Optional[float] = None,
    error_category: Optional[str] = None,
    **extra: Any,
) -> None:
    """Emit a structured log event without exposing secrets."""
    structured = {
        "event_type": event_type,
        "status": status,
        "request_id": request_id,
        "customer_id": customer_id,
        "thread_id": thread_id,
        "latency_ms": round(latency_ms, 2) if latency_ms is not None else None,
        "error_category": error_category,
        **extra,
    }
    logger.info(event_type, extra={"structured": structured})

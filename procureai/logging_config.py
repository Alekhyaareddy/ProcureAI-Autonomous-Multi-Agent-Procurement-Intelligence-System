"""Structured, low-risk application logging helpers."""

from __future__ import annotations

import logging


class SensitiveTextFilter(logging.Filter):
    """Prevent callers from attaching obvious credential/document keys as fields."""

    blocked_names = {"api_key", "gemini_api_key", "document_text", "prompt", "raw_content"}

    def filter(self, record: logging.LogRecord) -> bool:
        for key in tuple(record.__dict__):
            if key.lower() in self.blocked_names:
                record.__dict__[key] = "[REDACTED]"
        return True


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    root = logging.getLogger()
    if not any(isinstance(item, SensitiveTextFilter) for item in root.filters):
        root.addFilter(SensitiveTextFilter())

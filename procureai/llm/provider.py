"""Provider contract for structured extraction and grounded text generation."""

from __future__ import annotations

from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMProvider(Protocol):
    name: str
    model_name: str

    def generate_structured(self, prompt: str, response_model: type[T]) -> T: ...

    def generate_text(self, prompt: str) -> str: ...


class ProviderUnavailable(RuntimeError):
    """Raised when the selected LLM provider cannot be configured or reached."""


def _safe_json(payload: dict[str, Any]) -> str:
    """Small helper for provider payloads; avoid logging returned text."""
    import json
    return json.dumps(payload, ensure_ascii=False, default=str)

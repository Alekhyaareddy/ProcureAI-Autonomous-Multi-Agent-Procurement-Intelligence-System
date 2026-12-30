"""Deterministic provider used for tests and no-key local application mode."""

from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class MockLLMProvider:
    name = "mock"
    model_name = "mock-deterministic"

    def generate_structured(self, prompt: str, response_model: type[T]) -> T:
        """Return an explicitly empty extraction; deterministic parsing remains authoritative."""
        del prompt
        if response_model.__name__ == "QuoteExtraction":
            from procureai.documents.models import FieldEvidence
            missing=FieldEvidence(validation_status="missing",review_status="pending").model_dump()
            payload={name:missing for name in response_model.model_fields if name!="lines"}
            payload["lines"]=[]
            return response_model.model_validate(payload)
        return response_model.model_validate({})

    def generate_text(self, prompt: str) -> str:
        """Return a clearly identified, context-only response for offline mode."""
        lines = [line.strip() for line in prompt.splitlines() if line.strip()]
        context = [line for line in lines if line.startswith("SOURCE:") or line.startswith("EVIDENCE:")]
        if not context:
            return "Mock mode: the configured evidence does not contain an answer."
        return "Mock mode (no Gemini call): retrieved policy evidence follows. " + " ".join(context[:4])

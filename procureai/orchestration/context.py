"""Typed shared workflow context; agent outputs stay structured and traceable."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4


@dataclass
class WorkflowContext:
    requisition_id: str
    question: str | None = None
    document_id: str | None = None
    workflow_id: str = field(default_factory=lambda: str(uuid4()))
    agent_status: dict[str, str] = field(default_factory=dict)
    agent_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

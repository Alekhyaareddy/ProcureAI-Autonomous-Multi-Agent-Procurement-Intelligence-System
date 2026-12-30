"""Base interface and safe execution wrapper for specialized agents."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from procureai.agents.models import AgentOutput


class Agent(ABC):
    name = "agent"

    @abstractmethod
    def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        """Run the deterministic/provider-backed agent operation."""

    def run(self, context: dict[str, Any]) -> AgentOutput:
        started = datetime.now(timezone.utc)
        tick = time.perf_counter()
        try:
            data = self.execute(context)
            status, error_code, warnings = "succeeded", None, list(data.pop("_warnings", []))
        except Exception as exc:
            logging.getLogger(f"procureai.agents.{self.name}").exception(
                "Agent execution failed (%s)", type(exc).__name__
            )
            data, status, error_code, warnings = {}, "failed", type(exc).__name__, []
        completed = datetime.now(timezone.utc)
        return AgentOutput(
            agent_name=self.name,
            status=status,
            result=data,
            error_code=error_code,
            warnings=warnings,
            started_at=started,
            completed_at=completed,
            duration_ms=max(0, int((time.perf_counter() - tick) * 1000)),
        )

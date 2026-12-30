"""Structured agent outputs used across the custom Python workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_name: str
    status: Literal["succeeded", "failed", "skipped"]
    result: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    warnings: list[str] = Field(default_factory=list)
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)


class SupplierQuoteLine(BaseModel):
    quote_id: str
    quote_line_id: str
    sku: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    lead_days: int


class SupplierScore(BaseModel):
    supplier_id: str
    supplier_name: str
    eligible: bool
    price_score: float | None = None
    delivery_score: float | None = None
    quality_score: float | None = None
    reliability_score: float | None = None
    weighted_score: float | None = None
    score_coverage: float
    quote_ids: list[str] = Field(default_factory=list)
    eligible_quote_line_ids: list[str] = Field(default_factory=list)
    late_quote_ids: list[str] = Field(default_factory=list)
    quote_lines: list[SupplierQuoteLine] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SupplierEvaluationResult(BaseModel):
    requisition_id: str
    weight_config: dict[str, float]
    rankings: list[SupplierScore]
    recommended_supplier_id: str | None = None
    human_review_required: bool = True
    warnings: list[str] = Field(default_factory=list)


class AnomalyFinding(BaseModel):
    quote_line_id: str
    anomaly_score: float
    is_anomaly: bool
    severity: Literal["low", "medium", "high"]
    explanation: str
    features: dict[str, float | str]


class AnomalyDetectionResult(BaseModel):
    requisition_id: str
    model_version: str
    screened_count: int = 0
    trained_at: str | None = None
    training_count: int = 0
    findings: list[AnomalyFinding]
    evaluation_metrics: dict[str, float | int] | None = None
    human_review_required: bool = True
    warnings: list[str] = Field(default_factory=list)


class PolicyCitation(BaseModel):
    rule_id: str
    effective_from: str
    text: str
    distance: float


class PolicyTable(BaseModel):
    title: str
    columns: list[str]
    rows: list[list[str]]
    rule_id: str


class PolicyAnswer(BaseModel):
    question: str
    answer: str
    sources: list[PolicyCitation] = Field(default_factory=list)
    tables: list[PolicyTable] = Field(default_factory=list)
    confidence: float
    insufficient_context: bool
    provider: str
    provider_fallback: bool = False
    embedding_backend: str


class ProcurementDecision(BaseModel):
    requisition_id: str
    outcome: Literal[
        "RECOMMENDED", "NEEDS_HUMAN_REVIEW", "INSUFFICIENT_DATA",
        "POLICY_EXCEPTION", "NO_ELIGIBLE_SUPPLIER"
    ]
    selected_quote_id: str | None = None
    selected_supplier_id: str | None = None
    explanation: str
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    human_review_required: bool = True

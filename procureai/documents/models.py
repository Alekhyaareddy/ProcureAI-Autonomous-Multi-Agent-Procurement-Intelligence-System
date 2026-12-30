"""Strict schemas for document provenance and quotation extraction results.

This module defines contracts only. It does not call an LLM, perform financial
calculations, or write to the procurement database.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FileFormat = Literal["pdf", "xlsx"]
ReviewStatus = Literal["not_required", "pending", "approved", "rejected"]
ValidationStatus = Literal["unvalidated", "valid", "invalid", "missing", "ambiguous"]
IssueSeverity = Literal["info", "warning", "error"]
ExtractionStatus = Literal["complete", "partial", "needs_review", "failed"]


class StrictModel(BaseModel):
    """Base schema that rejects undeclared output fields."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class SourceReference(StrictModel):
    """Location of source evidence in a PDF or workbook."""

    page_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = Field(default=None, min_length=1, max_length=128)
    cell_reference: str | None = Field(default=None, min_length=1, max_length=64)
    excerpt: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_location(self) -> "SourceReference":
        pdf_location = self.page_number is not None
        workbook_location = self.sheet_name is not None and self.cell_reference is not None
        partial_workbook_location = (self.sheet_name is None) != (self.cell_reference is None)
        if partial_workbook_location or pdf_location == workbook_location:
            raise ValueError(
                "Provide exactly one location: a PDF page, or both workbook sheet and cell reference"
            )
        return self


class DocumentMetadata(StrictModel):
    """Metadata for an uploaded file stored under an application-generated key."""

    document_id: UUID
    source_filename: str = Field(min_length=1, max_length=255)
    storage_key: str = Field(pattern=r"^[0-9a-f-]{36}\.(pdf|xlsx)$")
    file_format: FileFormat
    media_type: Literal[
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ]
    size_bytes: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    synthetic: bool = False
    ingested_at: datetime

    @field_validator("ingested_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("ingested_at must include a timezone")
        return value


class FieldEvidence(StrictModel):
    """Original source value and the later validated representation."""

    original_value: str | None = None
    validated_value: str | int | Decimal | bool | None = None
    source_references: list[SourceReference] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    validation_status: ValidationStatus = "unvalidated"
    review_status: ReviewStatus = "pending"
    review_reason: str | None = Field(default=None, max_length=1000)


class QuoteLineExtraction(StrictModel):
    """Extracted values for one supplier quotation line."""

    sku: FieldEvidence
    description: FieldEvidence
    specification: FieldEvidence
    quantity: FieldEvidence
    unit: FieldEvidence
    service_term_months: FieldEvidence
    unit_price: FieldEvidence
    discount: FieldEvidence
    gst_rate_basis_points: FieldEvidence
    gst_amount: FieldEvidence
    shipping: FieldEvidence
    line_total: FieldEvidence
    merchandise_subtotal: FieldEvidence | None = None


class QuoteExtraction(StrictModel):
    """Document-level quotation fields and line items."""

    supplier_name: FieldEvidence
    supplier_identifier: FieldEvidence
    quotation_number: FieldEvidence
    quotation_date: FieldEvidence
    valid_until: FieldEvidence
    currency: FieldEvidence
    payment_terms: FieldEvidence
    quotation_total: FieldEvidence | None = None
    subtotal: FieldEvidence | None = None
    discount: FieldEvidence | None = None
    taxable_amount: FieldEvidence | None = None
    gst_rate_basis_points: FieldEvidence | None = None
    gst_amount: FieldEvidence | None = None
    shipping: FieldEvidence | None = None
    delivery: FieldEvidence | None = None
    warranty: FieldEvidence | None = None
    lines: list[QuoteLineExtraction] = Field(default_factory=list)


class SuggestedQuotationLine(StrictModel):
    sku: str | None = None


class ExtractionSuggestions(StrictModel):
    """Advisory line hints. Full extraction and evidence are computed locally."""

    lines: list[SuggestedQuotationLine] = Field(default_factory=list)


class ExtractionIssue(StrictModel):
    """A schema, parsing, or deterministic validation finding."""

    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=1000)
    severity: IssueSeverity
    field_path: str | None = Field(default=None, max_length=200)
    source_references: list[SourceReference] = Field(default_factory=list)


class ExtractionResult(StrictModel):
    """Auditable output envelope; never an authorization or database mutation."""

    extraction_id: UUID
    document: DocumentMetadata
    provider: str
    model: str | None = None
    status: ExtractionStatus
    quotation: QuoteExtraction | None = None
    quotations: list[QuoteExtraction] = Field(default_factory=list)
    issues: list[ExtractionIssue] = Field(default_factory=list)
    human_review_required: bool = True
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a timezone")
        return value


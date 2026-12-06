from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.db.models import DocumentType
from app.retrieval.intents import detect_section_intents


class GenerationEvidence(BaseModel):
    """The minimum retrieved evidence metadata permitted in generation context."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str = Field(min_length=1)
    document_title: str = Field(min_length=1)
    section_path: list[str] = Field(min_length=1)
    excerpt: str = Field(min_length=1)
    version: str = Field(min_length=1)
    effective_date: date

    @field_validator("citation_id", "document_title", "excerpt", "version")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("section_path")
    @classmethod
    def reject_blank_section_parts(cls, value: list[str]) -> list[str]:
        if any(not part.strip() for part in value):
            raise ValueError("section_path must not contain blank values")
        return value


class GenerationRequest(BaseModel):
    """Internal contract created only from authorized retrieval results and intents."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    evidence: list[GenerationEvidence] = Field(min_length=1, max_length=5)
    allowed_section_intents: tuple[str, ...] = Field(default_factory=tuple)

    @field_validator("question")
    @classmethod
    def reject_blank_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value

    @model_validator(mode="after")
    def require_unique_citation_ids(self) -> "GenerationRequest":
        citation_ids = [item.citation_id for item in self.evidence]
        if len(citation_ids) != len(set(citation_ids)):
            raise ValueError("generation evidence citation_id values must be unique")
        expected_intents = tuple(intent.name for intent in detect_section_intents(self.question))
        if self.allowed_section_intents != expected_intents:
            raise ValueError("allowed_section_intents must exactly match retrieval section intents for the question")
        return self


class GeneratedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    citation_ids: list[str] = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def reject_blank_claim_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("claim text must not be blank")
        return value

    @field_validator("citation_ids")
    @classmethod
    def require_unique_nonblank_citation_ids(cls, value: list[str]) -> list[str]:
        if any(not citation_id.strip() for citation_id in value):
            raise ValueError("claim citation_ids must not contain blank values")
        if len(value) != len(set(value)):
            raise ValueError("claim citation_ids must be unique")
        return value


class GenerationCitationEvidence(BaseModel):
    """Presentation-only evidence selected by validated generation citations."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str = Field(min_length=1)
    document_title: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    document_type: DocumentType
    version: str = Field(min_length=1)
    effective_date: date
    section_path: list[str] = Field(min_length=1)
    page_start: int | None
    page_end: int | None
    excerpt: str = Field(min_length=1)
    source_url: str = Field(min_length=1)

    @field_validator("citation_id", "document_title", "organization", "version", "excerpt", "source_url")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("section_path")
    @classmethod
    def reject_blank_section_parts(cls, value: list[str]) -> list[str]:
        if any(not part.strip() for part in value):
            raise ValueError("section_path must not contain blank values")
        return value


class GenerationResponse(BaseModel):
    """JSON-mode response contract; citation allowlist checks happen in a later validator."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "insufficient_evidence"]
    claims: list[GeneratedClaim] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    evidence: list[GenerationCitationEvidence] = Field(default_factory=list)

    @field_validator("limitations")
    @classmethod
    def reject_blank_limitations(cls, value: list[str]) -> list[str]:
        if any(not limitation.strip() for limitation in value):
            raise ValueError("limitations must not contain blank values")
        return value

    @model_validator(mode="after")
    def validate_status_claims(self) -> "GenerationResponse":
        if self.status == "answered" and not self.claims:
            raise ValueError("answered generation responses must include at least one claim")
        if self.status == "insufficient_evidence":
            if self.claims:
                raise ValueError("insufficient_evidence generation responses must not include claims")
            if self.evidence:
                raise ValueError("insufficient_evidence generation responses must not include evidence")
        return self

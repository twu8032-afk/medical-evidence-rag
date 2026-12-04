"""Persistent entities for traceable medical evidence.

Document versions and evidence chunks are append-only records. New source
material creates a new version instead of replacing a previously published
record, preserving every citation's route back to its original evidence.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def enum_values(enum_type: type[StrEnum]) -> list[str]:
    return [member.value for member in enum_type]


class DocumentType(StrEnum):
    DRUG_LABEL = "drug_label"
    CLINICAL_GUIDELINE = "clinical_guideline"
    REGULATORY_NOTICE = "regulatory_notice"
    CLINICAL_TRIAL_REGISTRATION = "clinical_trial_registration"


class DocumentVersionStatus(StrEnum):
    REGISTERED = "registered"
    VALIDATED = "validated"
    PARSED = "parsed"
    INDEXING = "indexing"
    PUBLISHED = "published"
    FAILED = "failed"


class IngestionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class IndexStatus(StrEnum):
    BUILDING = "building"
    PUBLISHED = "published"
    FAILED = "failed"


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICTING_SOURCES = "conflicting_sources"
    OUT_OF_SCOPE = "out_of_scope"


class RetrievalStrategy(StrEnum):
    KEYWORD = "keyword"
    VECTOR = "vector"


class GenerationExecutionStatus(StrEnum):
    RESERVED = "reserved"
    DISPATCHED = "dispatched"
    SUCCEEDED = "succeeded"
    PROVIDER_FAILED = "provider_failed"
    TIMEOUT = "timeout"
    INVALID_RESPONSE = "invalid_response"
    VALIDATION_REJECTED = "validation_rejected"


class GenerationBillingStatus(StrEnum):
    RESERVED = "reserved"
    SETTLED = "settled"
    RELEASED = "released"
    UNKNOWN = "unknown"
    SETTLEMENT_FAILED = "settlement_failed"


class GenerationReconciliationAction(StrEnum):
    CONFIRMED_NO_CHARGE = "confirmed_no_charge"
    CONFIRMED_CHARGE = "confirmed_charge"


class GenerationReconciliationMethod(StrEnum):
    PROVIDER_CONSOLE = "provider_console"
    PROVIDER_INVOICE = "provider_invoice"
    PROVIDER_SUPPORT_CONFIRMATION = "provider_support_confirmation"


class SourceDocument(Base):
    __tablename__ = "source_documents"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(500))
    organization: Mapped[str] = mapped_column(String(300))
    document_type: Mapped[DocumentType] = mapped_column(
        Enum(DocumentType, name="document_type", values_callable=enum_values)
    )
    source_url: Mapped[str] = mapped_column(String(2000))
    license_notice: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    versions: Mapped[list["DocumentVersion"]] = relationship(back_populates="source_document")


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("source_document_id", "file_sha256", name="uq_document_version_source_hash"),
        UniqueConstraint("source_document_id", "version_label", "effective_date", name="uq_document_version_identity"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_document_id: Mapped[UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="RESTRICT"))
    version_label: Mapped[str] = mapped_column(String(100))
    effective_date: Mapped[date] = mapped_column(Date)
    publication_date: Mapped[date | None] = mapped_column(Date)
    language: Mapped[str] = mapped_column(String(20), default="zh-CN")
    file_sha256: Mapped[str] = mapped_column(String(64))
    source_file_uri: Mapped[str] = mapped_column(String(2000))
    parser_version: Mapped[str] = mapped_column(String(100))
    status: Mapped[DocumentVersionStatus] = mapped_column(
        Enum(DocumentVersionStatus, name="document_version_status", values_callable=enum_values),
        default=DocumentVersionStatus.REGISTERED,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    source_document: Mapped[SourceDocument] = relationship(back_populates="versions")
    sections: Mapped[list["Section"]] = relationship(back_populates="document_version")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="document_version")


class Section(Base):
    __tablename__ = "sections"
    __table_args__ = (
        UniqueConstraint("document_version_id", "id", name="uq_section_version_id"),
        UniqueConstraint("document_version_id", "ordinal", name="uq_section_version_ordinal"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_version_id: Mapped[UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="RESTRICT"))
    parent_section_id: Mapped[UUID | None] = mapped_column(ForeignKey("sections.id", ondelete="RESTRICT"))
    ordinal: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str] = mapped_column(String(500))
    section_path: Mapped[list[str]] = mapped_column(ARRAY(String(500)))
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(String(20), default="text")
    text: Mapped[str] = mapped_column(Text)

    document_version: Mapped[DocumentVersion] = relationship(back_populates="sections")
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="section", viewonly=True, overlaps="chunks,document_version"
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "section_id"],
            ["sections.document_version_id", "sections.id"],
            name="fk_chunk_section_same_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("citation_id", name="uq_chunk_citation_id"),
        UniqueConstraint("document_version_id", "ordinal", name="uq_chunk_version_ordinal"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    citation_id: Mapped[str] = mapped_column(String(160))
    document_version_id: Mapped[UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="RESTRICT"))
    section_id: Mapped[UUID] = mapped_column()
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    source_locator: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    document_version: Mapped[DocumentVersion] = relationship(back_populates="chunks")
    section: Mapped[Section] = relationship(back_populates="chunks", overlaps="chunks,document_version")


class IndexVersion(Base):
    __tablename__ = "index_versions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    label: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[IndexStatus] = mapped_column(
        Enum(IndexStatus, name="index_status", values_callable=enum_values), default=IndexStatus.BUILDING
    )
    chunking_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    embedding_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    document_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedded_chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    total_latency_ms: Mapped[int | None] = mapped_column(Integer)
    total_prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_microunits: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IndexDocumentVersion(Base):
    __tablename__ = "index_document_versions"

    index_version_id: Mapped[UUID] = mapped_column(ForeignKey("index_versions.id", ondelete="RESTRICT"), primary_key=True)
    document_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("document_versions.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("document_versions.id", ondelete="RESTRICT"))
    index_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("index_versions.id", ondelete="RESTRICT"))
    status: Mapped[IngestionStatus] = mapped_column(
        Enum(IngestionStatus, name="ingestion_status", values_callable=enum_values), default=IngestionStatus.PENDING
    )
    input_manifest: Mapped[dict[str, Any]] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationCase(Base):
    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("dataset_name", "dataset_version", "question", name="uq_evaluation_case_dataset_question"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_name: Mapped[str] = mapped_column(String(100), default="legacy")
    dataset_version: Mapped[str] = mapped_column(String(100), default="legacy")
    dataset_scope: Mapped[str] = mapped_column(String(100), default="unclassified")
    category: Mapped[str] = mapped_column(String(100), default="unclassified")
    question: Mapped[str] = mapped_column(Text)
    expected_status: Mapped[AnswerStatus] = mapped_column(
        Enum(AnswerStatus, name="answer_status", values_callable=enum_values)
    )
    expected_answer: Mapped[str | None] = mapped_column(Text)
    acceptable_citation_ids: Mapped[list[str]] = mapped_column(ARRAY(String(160)))
    relevance_grades: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    annotation_version: Mapped[str] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    annotator_id: Mapped[str | None] = mapped_column(String(100))
    reviewer_id: Mapped[str | None] = mapped_column(String(100))
    reviewed_on: Mapped[date | None] = mapped_column(Date)
    review_status: Mapped[str | None] = mapped_column(String(30))


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_name: Mapped[str] = mapped_column(String(100))
    dataset_version: Mapped[str] = mapped_column(String(100))
    dataset_scope: Mapped[str] = mapped_column(String(100))
    strategy: Mapped[str] = mapped_column(String(100))
    index_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("index_versions.id", ondelete="RESTRICT"))
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    dataset_governance: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    code_revision: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30))
    case_count: Mapped[int] = mapped_column(Integer)
    summary_metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationCaseResult(Base):
    __tablename__ = "evaluation_case_results"
    __table_args__ = (UniqueConstraint("evaluation_run_id", "evaluation_case_id", name="uq_evaluation_run_case"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    evaluation_run_id: Mapped[UUID] = mapped_column(ForeignKey("evaluation_runs.id", ondelete="RESTRICT"))
    evaluation_case_id: Mapped[UUID] = mapped_column(ForeignKey("evaluation_cases.id", ondelete="RESTRICT"))
    expected_status: Mapped[AnswerStatus] = mapped_column(
        Enum(AnswerStatus, name="answer_status", values_callable=enum_values)
    )
    actual_status: Mapped[AnswerStatus | None] = mapped_column(
        Enum(AnswerStatus, name="answer_status", values_callable=enum_values)
    )
    returned_citation_ids: Mapped[list[str]] = mapped_column(ARRAY(String(160)))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_microunits: Mapped[int | None] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    failure_reason: Mapped[str | None] = mapped_column(Text)


class QueryAudit(Base):
    __tablename__ = "query_audits"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[str] = mapped_column(String(100), unique=True)
    query: Mapped[str] = mapped_column(Text)
    answer_status: Mapped[AnswerStatus] = mapped_column(
        Enum(AnswerStatus, name="query_answer_status", values_callable=enum_values)
    )
    index_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("index_versions.id", ondelete="RESTRICT"))
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model_config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_microunits: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GenerationBudgetPeriod(Base):
    """Monthly generation budget ledger, with all currency stored as integer micro USD."""

    __tablename__ = "generation_budget_periods"
    __table_args__ = (
        CheckConstraint("budget_limit_micro_usd >= 0", name="ck_generation_budget_period_limit_nonnegative"),
        CheckConstraint("settled_micro_usd >= 0", name="ck_generation_budget_period_settled_nonnegative"),
        CheckConstraint("reserved_micro_usd >= 0", name="ck_generation_budget_period_reserved_nonnegative"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    period_start: Mapped[date] = mapped_column(Date, unique=True)
    timezone: Mapped[str] = mapped_column(String(100), default="Asia/Singapore")
    budget_limit_micro_usd: Mapped[int] = mapped_column(BigInteger)
    settled_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class GenerationCall(Base):
    """Auditable lifecycle metadata for one generation call, excluding source text and completions."""

    __tablename__ = "generation_calls"
    __table_args__ = (
        CheckConstraint("reserved_micro_usd >= 0", name="ck_generation_call_reserved_nonnegative"),
        CheckConstraint("actual_micro_usd IS NULL OR actual_micro_usd >= 0", name="ck_generation_call_actual_nonnegative"),
        CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_generation_call_input_tokens_nonnegative"),
        CheckConstraint(
            "cached_input_tokens IS NULL OR cached_input_tokens >= 0",
            name="ck_generation_call_cached_input_tokens_nonnegative",
        ),
        CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_generation_call_output_tokens_nonnegative"),
        CheckConstraint(
            "reasoning_tokens IS NULL OR reasoning_tokens >= 0",
            name="ck_generation_call_reasoning_tokens_nonnegative",
        ),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="ck_generation_call_latency_nonnegative"),
        CheckConstraint(
            "(reconciliation_action IS NULL AND reconciliation_method IS NULL "
            "AND reconciliation_reference IS NULL AND reconciled_by IS NULL AND reconciled_at IS NULL) "
            "OR (reconciliation_action = 'confirmed_no_charge' AND billing_status = 'released' "
            "AND reconciliation_method IS NOT NULL AND reconciliation_reference IS NOT NULL "
            "AND btrim(reconciliation_reference) <> '' AND reconciled_by IS NOT NULL "
            "AND btrim(reconciled_by) <> '' AND reconciled_at IS NOT NULL) "
            "OR (reconciliation_action = 'confirmed_charge' AND billing_status = 'settled' "
            "AND reconciliation_method IS NOT NULL AND reconciliation_reference IS NOT NULL "
            "AND btrim(reconciliation_reference) <> '' AND reconciled_by IS NOT NULL "
            "AND btrim(reconciled_by) <> '' AND reconciled_at IS NOT NULL)",
            name="ck_generation_call_reconciliation_state",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[str] = mapped_column(String(100), unique=True)
    budget_period_id: Mapped[UUID] = mapped_column(
        ForeignKey("generation_budget_periods.id", ondelete="RESTRICT"), index=True
    )
    provider: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(100))
    reserved_micro_usd: Mapped[int] = mapped_column(BigInteger)
    actual_micro_usd: Mapped[int | None] = mapped_column(BigInteger)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger)
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    execution_status: Mapped[GenerationExecutionStatus] = mapped_column(
        Enum(
            GenerationExecutionStatus,
            name="generation_execution_status",
            values_callable=enum_values,
        )
    )
    billing_status: Mapped[GenerationBillingStatus] = mapped_column(
        Enum(
            GenerationBillingStatus,
            name="generation_billing_status",
            values_callable=enum_values,
        )
    )
    input_citation_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    claim_citation_map: Mapped[dict[str, list[str]]] = mapped_column(JSONB, default=dict)
    output_sha256: Mapped[str | None] = mapped_column(String(64))
    failure_code: Mapped[str | None] = mapped_column(String(100))
    pricing_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    reconciliation_action: Mapped[GenerationReconciliationAction | None] = mapped_column(
        Enum(
            GenerationReconciliationAction,
            name="generation_reconciliation_action",
            values_callable=enum_values,
        )
    )
    reconciliation_method: Mapped[GenerationReconciliationMethod | None] = mapped_column(
        Enum(
            GenerationReconciliationMethod,
            name="generation_reconciliation_method",
            values_callable=enum_values,
        )
    )
    reconciliation_reference: Mapped[str | None] = mapped_column(String(200))
    reconciled_by: Mapped[str | None] = mapped_column(String(100))
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

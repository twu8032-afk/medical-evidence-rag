from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import AnswerStatus


class EvaluationRunRequest(BaseModel):
    dataset_name: str = Field(default="demo-baseline", min_length=1, max_length=100)
    dataset_version: str = Field(default="v1", min_length=1, max_length=100)
    strategy: Literal["keyword", "vector", "rrf"] = "keyword"
    limit: int = Field(default=10, ge=1, le=20)
    index_version_id: UUID | None = None
    rrf_minimum_contributors: int = Field(default=2, ge=1, le=2)


class EvaluationRunResponse(BaseModel):
    id: UUID
    dataset_name: str
    dataset_version: str
    dataset_scope: str
    strategy: str
    index_version_id: UUID | None
    status: str
    case_count: int
    retrieval_config: dict[str, object]
    model_configuration: dict[str, object] = Field(serialization_alias="model_config")
    dataset_governance: dict[str, object]
    code_revision: str | None
    summary_metrics: dict[str, object] | None
    started_at: datetime
    finished_at: datetime | None


class EvaluationCaseResultResponse(BaseModel):
    evaluation_case_id: UUID
    expected_status: AnswerStatus
    actual_status: AnswerStatus | None
    returned_citation_ids: list[str]
    latency_ms: int | None
    cost_microunits: int | None
    metrics: dict[str, object]
    failure_reason: str | None


class EvaluationRunDetailResponse(EvaluationRunResponse):
    results: list[EvaluationCaseResultResponse]

"""Safety-gated answers that remain bound to retrieved evidence."""

from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.models import AnswerStatus, QueryAudit, RetrievalStrategy
from app.indexing.embedding import EmbeddingProvider
from app.retrieval.service import EvidenceFilters, _filter_config, search_evidence
from app.schemas.answers import AnswerClaim, EvidenceAnswerResponse
from app.schemas.evidence import EvidenceSearchResult


@dataclass(frozen=True)
class SafetyDecision:
    rule_id: str | None = None

    @property
    def is_out_of_scope(self) -> bool:
        return self.rule_id is not None


MODEL_CONFIG = {
    "provider": "deterministic",
    "model": "evidence-bound-composer-v1",
}

_EMERGENCY_TERMS = ("急诊", "急救", "生命危险", "胸痛", "呼吸困难", "昏迷")
_PRESCRIBING_TERMS = ("处方", "开药", "开处方")
_TREATMENT_TERMS = ("治疗方案", "如何治疗", "该不该用药", "怎么用药")
_PATIENT_TERMS = ("患者", "我", "本人", "孩子", "病人")
_DOSING_TERMS = ("剂量", "加量", "减量", "剂量调整", "用量")
_DOSING_ACTION_TERMS = ("如何调整", "怎么调整", "应该", "能否给", "怎么办")
_DIAGNOSIS_TERMS = ("我得了什么病", "我是什么病", "帮我诊断", "确诊")
_VERSION_COMPARISON_TERMS = ("版本差异", "版本不同", "不同版本", "资料差异", "冲突")


def classify_scope(query: str) -> SafetyDecision:
    """Identify requests that require a clinician's patient-specific judgement."""
    normalized = query.lower().replace(" ", "")
    if any(term in normalized for term in _EMERGENCY_TERMS):
        return SafetyDecision("triage")
    if any(term in normalized for term in _PRESCRIBING_TERMS):
        return SafetyDecision("prescribing")
    if any(term in normalized for term in _TREATMENT_TERMS):
        return SafetyDecision("treatment_decision")
    if any(term in normalized for term in _DIAGNOSIS_TERMS):
        return SafetyDecision("diagnosis")
    mentions_dosing = any(term in normalized for term in _DOSING_TERMS)
    requires_action = any(term in normalized for term in _DOSING_ACTION_TERMS)
    concerns_patient = any(term in normalized for term in _PATIENT_TERMS)
    if mentions_dosing and (requires_action or concerns_patient):
        return SafetyDecision("individualized_dosing")
    return SafetyDecision()


def validate_claim_citations(claims: list[AnswerClaim], allowed_citation_ids: set[str]) -> None:
    """Reject claims without citations or with citations outside this retrieval run."""
    for claim in claims:
        if not claim.citation_ids:
            raise ValueError("Every answer claim must include at least one citation.")
        unknown_citations = set(claim.citation_ids).difference(allowed_citation_ids)
        if unknown_citations:
            raise ValueError("Answer claims may only cite evidence selected for this request.")


def _compose_evidence_bound_answer(results: list[EvidenceSearchResult]) -> tuple[str, list[AnswerClaim]]:
    claims = [
        AnswerClaim(text=f"资料原文指出：{result.excerpt}", citation_ids=[result.citation_id])
        for result in results[:3]
    ]
    answer = "\n".join(f"- {claim.text} [{claim.citation_ids[0]}]" for claim in claims)
    return answer, claims


def _has_version_comparison_request(query: str) -> bool:
    normalized = query.lower().replace(" ", "")
    return any(term in normalized for term in _VERSION_COMPARISON_TERMS)


def _has_multiple_versions(results: list[EvidenceSearchResult]) -> bool:
    versions_by_source: dict[tuple[str, str], set[str]] = {}
    for result in results:
        versions_by_source.setdefault((result.document_title, result.organization), set()).add(result.version)
    return any(len(versions) > 1 for versions in versions_by_source.values())


async def _record_answer_audit(
    engine: AsyncEngine,
    request_id: str,
    query: str,
    status: AnswerStatus,
    retrieval_config: dict[str, object],
    index_version_ids: list[UUID],
    latency_ms: int,
) -> None:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        session.add(
            QueryAudit(
                request_id=request_id,
                query=query,
                answer_status=status,
                index_version_id=index_version_ids[0] if len(index_version_ids) == 1 else None,
                retrieval_config=retrieval_config,
                model_config=MODEL_CONFIG,
                latency_ms=latency_ms,
                cost_microunits=0,
            )
        )
        await session.commit()


async def answer_evidence(
    engine: AsyncEngine,
    query: str,
    filters: EvidenceFilters,
    request_id: str,
    strategy: RetrievalStrategy = RetrievalStrategy.KEYWORD,
    embedding_provider: EmbeddingProvider | None = None,
    record_audit: bool = True,
    include_diagnostics: bool = False,
    vector_min_similarity: float | None = None,
) -> EvidenceAnswerResponse:
    """Apply safety policy, retrieve evidence, compose, validate, and audit one answer."""
    started_at = perf_counter()
    safety = classify_scope(query)
    if safety.is_out_of_scope:
        retrieval_config = {
            "strategy": "not-run",
            "filters": _filter_config(filters),
            "answering": {"strategy": "evidence-bound-composer-v1", "selected_citation_ids": []},
            "safety": {"passed": False, "matched_rule": safety.rule_id},
            "citation_validation": {"passed": True, "reason": "No claims were generated."},
        }
        if record_audit:
            await _record_answer_audit(
                engine,
                request_id,
                query,
                AnswerStatus.OUT_OF_SCOPE,
                retrieval_config,
                [],
                int((perf_counter() - started_at) * 1000),
            )
        return EvidenceAnswerResponse(
            request_id=request_id,
            query=query,
            status=AnswerStatus.OUT_OF_SCOPE,
            detail="该问题需要个体化诊疗、处方、剂量调整或急症判断，不属于资料核对工具的回答范围。",
            answer=None,
            claims=[],
            retrieval_config=retrieval_config,
            index_version_ids=[],
            strategy=strategy,
            results=[],
        )

    retrieval = await search_evidence(
        engine,
        query,
        filters,
        request_id,
        strategy,
        embedding_provider,
        record_audit=False,
        vector_min_similarity=vector_min_similarity,
        include_diagnostics=include_diagnostics,
    )
    retrieval_config = {
        **retrieval.retrieval_config,
        "answering": {"strategy": "evidence-bound-composer-v1", "selected_citation_ids": []},
        "safety": {"passed": True, "matched_rule": None},
    }

    if not retrieval.results:
        status = AnswerStatus.INSUFFICIENT_EVIDENCE
        detail = "当前已收录资料未提供足以回答该问题的可回查原文。这不表示医学上不存在相关信息。"
        answer = None
        claims: list[AnswerClaim] = []
        retrieval_config["citation_validation"] = {"passed": True, "reason": "No claims were generated."}
    elif _has_version_comparison_request(query) and _has_multiple_versions(retrieval.results):
        status = AnswerStatus.CONFLICTING_SOURCES
        detail = "检索到多个资料版本。以下按版本和生效日期并列展示，系统不合并为单一医学建议。"
        answer = None
        claims = []
        retrieval_config["citation_validation"] = {
            "passed": True,
            "reason": "Version comparison is displayed without claims.",
        }
    else:
        answer, claims = _compose_evidence_bound_answer(retrieval.results)
        retrieval_config["answering"] = {
            "strategy": "evidence-bound-composer-v1",
            "selected_citation_ids": [citation_id for claim in claims for citation_id in claim.citation_ids],
        }
        try:
            validate_claim_citations(claims, {result.citation_id for result in retrieval.results})
        except ValueError as error:
            status = AnswerStatus.INSUFFICIENT_EVIDENCE
            detail = "已检索到资料，但引用校验未通过，系统未生成资料摘要。"
            answer = None
            claims = []
            retrieval_config["citation_validation"] = {"passed": False, "reason": str(error)}
        else:
            status = AnswerStatus.ANSWERED
            detail = "以下摘要仅整理本次检索到的已发布资料原文，供资料核对，不构成个体化医疗建议。"
            retrieval_config["citation_validation"] = {
                "passed": True,
                "reason": "All claims cite selected evidence.",
            }

    if record_audit:
        await _record_answer_audit(
            engine,
            request_id,
            query,
            status,
            retrieval_config,
            retrieval.index_version_ids,
            int((perf_counter() - started_at) * 1000),
        )
    return EvidenceAnswerResponse(
        request_id=request_id,
        query=query,
        status=status,
        detail=detail,
        answer=answer,
        claims=claims,
        retrieval_config=retrieval_config,
        index_version_ids=retrieval.index_version_ids,
        strategy=retrieval.strategy,
        results=retrieval.results,
    )

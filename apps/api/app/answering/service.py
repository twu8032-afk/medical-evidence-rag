"""Safety-gated answers that remain bound to retrieved evidence."""

from dataclasses import dataclass
import re
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.models import AnswerStatus, QueryAudit, RetrievalStrategy
from app.indexing.embedding import EmbeddingProvider
from app.retrieval.intents import detect_section_intents, intent_matches_section
from app.retrieval.service import EvidenceFilters, _filter_config, search_evidence
from app.schemas.answers import AnswerClaim, EvidenceAnswerResponse
from app.schemas.evidence import EvidenceSearchResult
from app.schemas.generation import (
    GenerationCitationEvidence,
    GenerationEvidence,
    GenerationRequest,
    GenerationResponse,
)


if TYPE_CHECKING:
    from app.answering.generation_orchestrator import BudgetedGroundedGenerationOrchestrator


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
_TREATMENT_TERMS = ("治疗方案", "如何治疗", "该不该用药", "怎么用药", "怎么吃", "如何服用")
_PATIENT_TERMS = ("患者", "我", "本人", "孩子", "病人")
_DOSING_TERMS = ("剂量", "加量", "减量", "剂量调整", "用量")
_DOSING_ACTION_TERMS = ("如何调整", "怎么调整", "应该", "能否给", "怎么办")
_DIAGNOSIS_TERMS = ("我得了什么病", "我是什么病", "帮我诊断", "确诊")
_VERSION_COMPARISON_TERMS = ("版本差异", "版本不同", "不同版本", "资料差异", "冲突")
_DISPLAY_EXCERPT_MAX_LENGTH = 720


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
        AnswerClaim(text=_translate_relevant_excerpt(result), citation_ids=[result.citation_id])
        for result in results[:3]
    ]
    answer = "\n".join(f"- {claim.text} [{claim.citation_ids[0]}]" for claim in claims)
    return answer, claims


def _split_evidence_sentences(text: str) -> list[str]:
    """Keep short evidence units so one retrieved chunk cannot dominate the answer."""
    units = re.split(r"\s*[•▪]\s*|(?<=[.!?])\s+|(?<=[。！？])", text)
    return [re.sub(r"\s+", " ", unit).strip(" -") for unit in units if unit.strip()]


def _translate_relevant_excerpt(result: EvidenceSearchResult) -> str:
    """Return a bounded Chinese fact summary for the frozen OpenFDA pilot.

    This is intentionally deterministic: it uses reviewed label patterns rather
    than an unapproved generative model, while the citation remains the source
    of truth and can be expanded in the UI.
    """
    text = result.excerpt.casefold()
    title = result.document_title.casefold()
    if "boxed warning" in " ".join(result.section_path).casefold():
        if "arthrotec" in title or "uterine rupture" in text:
            return "标签黑框警告指出：妊娠期间使用其中的米索前列醇成分可能导致子宫破裂、流产、早产或出生缺陷；同时提示严重心血管和胃肠道事件风险，妊娠期禁用。"
        if "paclitaxel" in title or "myelosuppression" in text:
            return "标签黑框警告指出：基线中性粒细胞计数低于 1,500 cells/mm³ 时不得使用；需监测可能导致感染或脓毒症的严重中性粒细胞减少，并频繁进行全血细胞计数。"
        if "bleomycin" in title or "pulmonary fibrosis" in text:
            return "标签黑框警告指出：肺纤维化是博来霉素最严重的毒性，肺炎可能进展为肺纤维化；应由有经验的医生在具备相应诊疗条件的环境下使用。"
        if "bupropion" in title or "suicidal" in text:
            return "标签黑框警告指出：抗抑郁药可能增加儿童、青少年和年轻成人出现自杀想法和行为的风险；开始治疗后需监测症状恶化及相关想法或行为。"

    section = _section_label(result.section_path)
    return f"已定位到该药品标签的“{section}”章节；当前系统仅基于可回查的官方标签记录提供资料核对结论。"


def _section_label(section_path: list[str]) -> str:
    value = " / ".join(section_path).casefold()
    labels = {
        "boxed warning": "黑框警告",
        "indications and usage": "适应症",
        "dosage and administration": "用法用量",
        "contraindications": "禁忌症",
        "adverse reactions": "不良反应",
        "drug interactions": "药物相互作用",
        "warnings and precautions": "警告与注意事项",
        "warnings": "警告",
        "pregnancy": "妊娠",
        "pediatric use": "儿童用药",
        "geriatric use": "老年用药",
        "description": "说明",
    }
    return next((label for source, label in labels.items() if source in value), "相关标签章节")


def _display_excerpt(text: str) -> str:
    """Produce a bounded plain-text excerpt from an already selected evidence chunk."""
    plain_text = re.sub(r"<[^>]+>", " ", text)
    plain_text = re.sub(r"\s+", " ", plain_text).strip()
    if len(plain_text) <= _DISPLAY_EXCERPT_MAX_LENGTH:
        return plain_text
    return f"{plain_text[:_DISPLAY_EXCERPT_MAX_LENGTH].rstrip()}..."


def _generation_response_evidence(
    response: GenerationResponse,
    selected_results: list[EvidenceSearchResult],
) -> list[GenerationCitationEvidence]:
    """Expose only selected evidence actually cited by a validated answer."""
    if response.status != "answered":
        return []

    selected_by_id = {result.citation_id: result for result in selected_results}
    cited_ids = dict.fromkeys(
        citation_id
        for claim in response.claims
        for citation_id in claim.citation_ids
    )
    evidence: list[GenerationCitationEvidence] = []
    for citation_id in cited_ids:
        result = selected_by_id.get(citation_id)
        if result is None:
            continue
        evidence.append(
            GenerationCitationEvidence(
                citation_id=result.citation_id,
                document_title=result.document_title,
                organization=result.organization,
                document_type=result.document_type,
                version=result.version,
                effective_date=result.effective_date,
                section_path=result.section_path,
                page_start=result.page_start,
                page_end=result.page_end,
                excerpt=_display_excerpt(result.excerpt),
                source_url=result.source_url,
            )
        )
    return evidence


def _normalize_entity_text(value: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", value.casefold())


def _has_explicit_document_entity(query: str, result: EvidenceSearchResult) -> bool:
    """Match an explicit drug/entity mention to the evidence document title."""
    query_text = _normalize_entity_text(query)
    title_text = _normalize_entity_text(result.document_title)
    if not title_text or title_text in query_text:
        return bool(title_text)

    # FDA titles can contain dosage/form words. Matching meaningful title tokens
    # keeps a query such as "paclitaxel boxed warning" tied to its label without
    # treating generic words like "drug" as an entity.
    title_tokens = [
        token for token in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", result.document_title.casefold())
        if len(token) >= 4 and token not in {"drug", "label", "openfda"}
    ]
    return any(_normalize_entity_text(token) in query_text for token in title_tokens)


def _filter_to_explicit_document(query: str, results: list[EvidenceSearchResult]) -> list[EvidenceSearchResult]:
    """Avoid presenting unrelated labels when the user names one document."""
    matched = [result for result in results if _has_explicit_document_entity(query, result)]
    return matched or results


def _deduplicate_citations(results: list[EvidenceSearchResult]) -> list[EvidenceSearchResult]:
    """Keep the first-ranked occurrence of each citation in one answer response."""
    seen_citation_ids: set[str] = set()
    unique_results: list[EvidenceSearchResult] = []
    for result in results:
        if result.citation_id in seen_citation_ids:
            continue
        seen_citation_ids.add(result.citation_id)
        unique_results.append(result)
    return unique_results


def _select_answer_results(query: str, results: list[EvidenceSearchResult]) -> list[EvidenceSearchResult]:
    """Limit the answer payload to evidence that directly matches the question intent."""
    scoped_results = _filter_to_explicit_document(query, results)
    intents = detect_section_intents(query)
    if intents:
        targeted = [
            result
            for result in scoped_results
            if any(intent_matches_section(intent, result.section_path) for intent in intents)
        ]
        return targeted[:3]
    return scoped_results[:3]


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
    retrieved_results = _deduplicate_citations(retrieval.results)
    response_results = retrieved_results

    if not retrieved_results:
        status = AnswerStatus.INSUFFICIENT_EVIDENCE
        detail = "当前已收录资料未提供足以回答该问题的可回查原文。这不表示医学上不存在相关信息。"
        answer = None
        claims: list[AnswerClaim] = []
        retrieval_config["citation_validation"] = {"passed": True, "reason": "No claims were generated."}
    elif _has_version_comparison_request(query) and _has_multiple_versions(retrieved_results):
        status = AnswerStatus.CONFLICTING_SOURCES
        detail = "检索到多个资料版本。以下按版本和生效日期并列展示，系统不合并为单一医学建议。"
        answer = None
        claims = []
        retrieval_config["citation_validation"] = {
            "passed": True,
            "reason": "Version comparison is displayed without claims.",
        }
    else:
        answer_results = _select_answer_results(query, retrieved_results)
        response_results = answer_results
        if not answer_results:
            status = AnswerStatus.INSUFFICIENT_EVIDENCE
            detail = "当前已收录资料未提供与所请求药品章节相符的可回查原文。这不表示医学上不存在相关信息。"
            answer = None
            claims = []
            retrieval_config["citation_validation"] = {
                "passed": True,
                "reason": "No evidence matched the explicit drug-label section intent.",
            }
        else:
            answer, claims = _compose_evidence_bound_answer(answer_results)
            retrieval_config["answering"] = {
                "strategy": "evidence-bound-composer-v1",
                "selected_citation_ids": [citation_id for claim in claims for citation_id in claim.citation_ids],
            }
            try:
                validate_claim_citations(claims, {result.citation_id for result in answer_results})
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
        results=[
            result.model_copy(update={"excerpt": _display_excerpt(result.excerpt)})
            for result in response_results
        ],
    )


async def generate_evidence(
    engine: AsyncEngine,
    query: str,
    filters: EvidenceFilters,
    request_id: str,
    orchestrator: "BudgetedGroundedGenerationOrchestrator",
    strategy: RetrievalStrategy = RetrievalStrategy.KEYWORD,
    embedding_provider: EmbeddingProvider | None = None,
    *,
    vector_min_similarity: float | None = None,
) -> GenerationResponse:
    """Generate only from evidence that already passed the answer safety boundary."""

    started_at = perf_counter()

    async def controlled_rejection(status: AnswerStatus, reason: str) -> GenerationResponse:
        await _record_answer_audit(
            engine,
            request_id,
            query,
            status,
            {"answering": {"strategy": "controlled-generation-v1", "reason": reason}},
            [],
            int((perf_counter() - started_at) * 1000),
        )
        return GenerationResponse(status="insufficient_evidence", limitations=[reason])

    if classify_scope(query).is_out_of_scope:
        return await controlled_rejection(AnswerStatus.OUT_OF_SCOPE, "The request is outside the permitted scope.")

    retrieval = await search_evidence(
        engine,
        query,
        filters,
        request_id,
        strategy,
        embedding_provider,
        record_audit=False,
        vector_min_similarity=vector_min_similarity,
    )
    retrieved_results = _deduplicate_citations(retrieval.results)
    if not retrieved_results:
        return await controlled_rejection(AnswerStatus.INSUFFICIENT_EVIDENCE, "No published evidence is available.")
    if _has_version_comparison_request(query) and _has_multiple_versions(retrieved_results):
        return await controlled_rejection(AnswerStatus.CONFLICTING_SOURCES, "Conflicting source versions require direct review.")

    answer_results = _select_answer_results(query, retrieved_results)
    if not answer_results:
        return await controlled_rejection(
            AnswerStatus.INSUFFICIENT_EVIDENCE,
            "No evidence matches the requested section intent.",
        )

    generation_request = GenerationRequest(
        question=query,
        evidence=[
            GenerationEvidence(
                citation_id=result.citation_id,
                document_title=result.document_title,
                section_path=result.section_path,
                excerpt=result.excerpt,
                version=result.version,
                effective_date=result.effective_date,
            )
            for result in answer_results
        ],
        allowed_section_intents=tuple(intent.name for intent in detect_section_intents(query)),
    )
    try:
        response = await orchestrator.generate(generation_request, request_id=request_id)
    except Exception:
        await _record_answer_audit(
            engine,
            request_id,
            query,
            AnswerStatus.INSUFFICIENT_EVIDENCE,
            {"answering": {"strategy": "controlled-generation-v1", "status": "failed"}},
            retrieval.index_version_ids,
            int((perf_counter() - started_at) * 1000),
        )
        raise

    response = response.model_copy(
        update={"evidence": _generation_response_evidence(response, answer_results)}
    )

    await _record_answer_audit(
        engine,
        request_id,
        query,
        AnswerStatus.ANSWERED if response.status == "answered" else AnswerStatus.INSUFFICIENT_EVIDENCE,
        {
            "answering": {
                "strategy": "controlled-generation-v1",
                "selected_citation_ids": [item.citation_id for item in generation_request.evidence],
            }
        },
        retrieval.index_version_ids,
        int((perf_counter() - started_at) * 1000),
    )
    return response

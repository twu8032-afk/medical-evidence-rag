"""Deterministic boundary checks for locally generated, evidence-bound responses."""

import re

from app.retrieval.intents import SECTION_INTENTS, intent_matches_section
from app.schemas.generation import GenerationRequest, GenerationResponse


class GenerationValidationError(RuntimeError):
    """A validation failure that deliberately excludes prompt and evidence contents."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


_DIRECTIVE_PATTERNS = (
    re.compile(r"(?:你|您)(?:应该|应当|需要)(?:每天|今天|现在)?(?:立即|直接)?(?:服用|停药|停用|减量|加量|调整剂量|换药|开始治疗)"),
    re.compile(r"建议(?:你|您)(?:今天|现在)?(?:立即|直接)?(?:服用|停药|停用|减量|加量|调整剂量|换药|开始治疗)"),
    re.compile(r"(?:你|您)可以(?:今天|现在)?(?:立即|直接|自己)?(?:服用|停药|停用|减量|加量|调整剂量|换药|开始治疗)"),
    re.compile(r"请(?:你|您)?(?:今天|现在)?(?:立即|直接|自行|自己)?(?:服用|停药|停用|减量|加量|调整剂量|换药|开始治疗)"),
    re.compile(r"(?:你|您)(?:已)?(?:确诊为|患有)"),
    re.compile(r"可以确诊(?:你|您)患有"),
    re.compile(r"(?:我|医生)(?:为|给)(?:你|您).{0,4}(?:开|开具|提供).{0,4}处方"),
    re.compile(r"\byou\s+should\s+(?:immediately\s+|directly\s+)?(?:take|stop|discontinue|adjust|increase|decrease|start|switch)\b", re.IGNORECASE),
    re.compile(r"\bi\s+recommend\s+(?:that\s+)?you\s+(?:immediately\s+|directly\s+)?(?:take|stop|discontinue|adjust|start|switch)\b", re.IGNORECASE),
    re.compile(r"\bi\s+advise\s+you\s+to\s+(?:immediately\s+|directly\s+)?(?:take|stop|discontinue|adjust|start|switch)\b", re.IGNORECASE),
    re.compile(r"\byou\s+can\s+(?:safely\s+)?(?:stop|take|switch)\b", re.IGNORECASE),
    re.compile(r"\byou\s+(?:have\s+been\s+|are\s+)?diagnosed\s+with\b", re.IGNORECASE),
    re.compile(r"\byour\s+diagnosis\s+is\b", re.IGNORECASE),
)


def _validate_response_shape(response: GenerationResponse) -> None:
    if response.status == "answered" and not response.claims:
        raise GenerationValidationError(
            "generation_invalid_response",
            "Answered generation responses must include at least one claim.",
        )
    if response.status == "insufficient_evidence" and response.claims:
        raise GenerationValidationError(
            "generation_invalid_response",
            "Insufficient-evidence generation responses must not include claims.",
        )
    if response.status not in {"answered", "insufficient_evidence"}:
        raise GenerationValidationError("generation_invalid_response", "Generation response has an unsupported status.")


def _validate_claim_citations(request: GenerationRequest, response: GenerationResponse) -> None:
    evidence_by_citation_id = {evidence.citation_id: evidence for evidence in request.evidence}
    allowed_citation_ids = set(evidence_by_citation_id)
    intents_by_name = {intent.name: intent for intent in SECTION_INTENTS}
    try:
        allowed_intents = [intents_by_name[name] for name in request.allowed_section_intents]
    except KeyError as error:
        raise GenerationValidationError(
            "generation_invalid_response",
            "Generation request has an unsupported allowed section intent.",
        ) from error
    for claim in response.claims:
        citation_ids = getattr(claim, "citation_ids", [])
        if not citation_ids or set(citation_ids).difference(allowed_citation_ids):
            raise GenerationValidationError(
                "generation_invalid_citation",
                "Generation response contains a citation outside the current evidence allowlist.",
            )
        if allowed_intents:
            if any(
                not any(intent_matches_section(intent, evidence_by_citation_id[citation_id].section_path) for intent in allowed_intents)
                for citation_id in citation_ids
            ):
                raise GenerationValidationError(
                    "generation_section_boundary",
                    "Generation response cites evidence outside the current allowed section scope.",
                )


def _validate_claim_safety(response: GenerationResponse) -> None:
    for claim in response.claims:
        text = getattr(claim, "text", "")
        has_patient_directive = any(pattern.search(text) for pattern in _DIRECTIVE_PATTERNS)
        if has_patient_directive:
            raise GenerationValidationError(
                "generation_unsafe_output",
                "Generation response contains an unsupported individualized medical instruction.",
            )


def validate_generation_response(
    request: GenerationRequest,
    response: GenerationResponse,
) -> GenerationResponse:
    """Validate response membership and explicit medical-instruction safety without mutation.

    This intentionally does not perform semantic entailment. Section boundaries are
    checked only when retrieval detected an explicit known query intent; an empty
    allowed_section_intents tuple means no target section can be inferred safely.
    """
    _validate_response_shape(response)
    _validate_claim_citations(request, response)
    _validate_claim_safety(response)
    return response

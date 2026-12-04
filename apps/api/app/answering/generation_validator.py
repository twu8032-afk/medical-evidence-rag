"""Deterministic boundary checks for locally generated, evidence-bound responses."""

import re

from app.answering.service import classify_scope
from app.retrieval.intents import SECTION_INTENTS, intent_matches_section
from app.schemas.generation import GenerationRequest, GenerationResponse


class GenerationValidationError(RuntimeError):
    """A validation failure that deliberately excludes prompt and evidence contents."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


_DIRECTIVE_PATTERNS = (
    re.compile(r"(?:请|应|应该|需要|建议|可以|可)(?:自行|自己)(?:开始|停止|停药|停用|加量|减量|调整|服用|治疗)"),
    re.compile(r"(?:你|患者|病人|本人).{0,16}(?:应|应该|需要|建议|可以|可).{0,16}(?:加量|减量|调整.{0,4}剂量|停止.{0,4}(?:用药|治疗)|开始.{0,4}(?:用药|治疗)|服用)"),
    re.compile(r"(?:你|患者|病人|本人).{0,12}(?:患有|诊断为|确诊为)"),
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
        safety = classify_scope(text)
        unsafe_scope = safety.is_out_of_scope and safety.rule_id != "treatment_decision"
        has_patient_directive = any(pattern.search(text) for pattern in _DIRECTIVE_PATTERNS)
        if unsafe_scope or has_patient_directive:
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

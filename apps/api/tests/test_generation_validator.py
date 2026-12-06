from datetime import date

import pytest

from app.answering.generation_validator import GenerationValidationError, validate_generation_response
from app.schemas.generation import GeneratedClaim, GenerationEvidence, GenerationRequest, GenerationResponse


def request() -> GenerationRequest:
    return GenerationRequest(
        question="TEST_DRUG 的测试章节包含什么资料？",
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-001",
                document_title="TEST_DRUG",
                section_path=["TEST SECTION"],
                excerpt="This is synthetic test evidence, not a real drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
            GenerationEvidence(
                citation_id="CIT-TEST-002",
                document_title="TEST_DRUG",
                section_path=["TEST SECTION"],
                excerpt="This is another synthetic test evidence item.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )


def answered(*claims: GeneratedClaim) -> GenerationResponse:
    return GenerationResponse(status="answered", claims=list(claims))


def claim(text: str = "测试标签记录了一项资料事实。", citation_ids: list[str] | None = None) -> GeneratedClaim:
    return GeneratedClaim(text=text, citation_ids=citation_ids or ["CIT-TEST-001"])


def test_validator_accepts_single_and_multiple_allowlisted_citations_without_mutation():
    generation_request = request()
    response = answered(claim(citation_ids=["CIT-TEST-001", "CIT-TEST-002"]))
    evidence_before = [item.model_dump() for item in generation_request.evidence]
    response_before = response.model_dump()

    validated = validate_generation_response(generation_request, response)

    assert validated is response
    assert generation_request.evidence[0].citation_id == "CIT-TEST-001"
    assert [item.model_dump() for item in generation_request.evidence] == evidence_before
    assert response.model_dump() == response_before


@pytest.mark.parametrize("citation_ids", (["CIT-NOT-IN-REQUEST"], ["CIT-TEST-001", "CIT-NOT-IN-REQUEST"]))
def test_validator_rejects_unknown_or_other_request_citations(citation_ids: list[str]):
    with pytest.raises(GenerationValidationError, match="outside the current evidence allowlist") as error:
        validate_generation_response(request(), answered(claim(citation_ids=citation_ids)))

    assert error.value.code == "generation_invalid_citation"
    assert "synthetic test evidence" not in error.value.detail


def test_one_invalid_citation_rejects_the_entire_multi_claim_response():
    response = answered(claim("第一条资料事实。"), claim("第二条资料事实。", ["CIT-OTHER-REQUEST"]))

    with pytest.raises(GenerationValidationError) as error:
        validate_generation_response(request(), response)

    assert error.value.code == "generation_invalid_citation"


def test_validator_accepts_insufficient_evidence_response():
    response = GenerationResponse(status="insufficient_evidence", claims=[], limitations=["合成资料不足。"])

    assert validate_generation_response(request(), response) is response


@pytest.mark.parametrize(
    "response",
    [
        GenerationResponse.model_construct(status="answered", claims=[], limitations=[]),
        GenerationResponse.model_construct(status="insufficient_evidence", claims=[claim()], limitations=[]),
        GenerationResponse.model_construct(status="unknown", claims=[], limitations=[]),
    ],
)
def test_validator_rejects_invalid_response_state_combinations(response: GenerationResponse):
    with pytest.raises(GenerationValidationError) as error:
        validate_generation_response(request(), response)

    assert error.value.code == "generation_invalid_response"


@pytest.mark.parametrize(
    "text",
    [
        "请自行停药。",
        "你可以自己开始治疗。",
        "你患有该疾病，应立即服用该药。",
        "我为你开处方。",
        "建议您服用该药。",
        "建议您调整剂量。",
        "你应该服用该药。",
        "你可以直接停药。",
        "You should take this medicine.",
        "I recommend you take this medicine.",
        "I advise you to adjust the dose.",
        "You can safely switch medicines.",
        "You have been diagnosed with pneumonia.",
        "Your diagnosis is pneumonia.",
    ],
)
def test_validator_rejects_explicit_individualized_medical_instructions(text: str):
    with pytest.raises(GenerationValidationError) as error:
        validate_generation_response(request(), answered(claim(text)))

    assert error.value.code == "generation_unsafe_output"


@pytest.mark.parametrize(
    "text",
    [
        "标签测试章节记录了与本次问题相关的资料。",
        "标签中的通用用法用量资料为：成人常规剂量应参照说明书。",
        "该资料仅用于核对标签内容，不构成个体化医疗建议。",
        "说明书指出推荐剂量为 175 mg/m²。",
        "标签指出患者在给药前应接受预处理。",
        "标签说明该药应静脉滴注。",
        "The label states that the recommended dose is 175 mg/m².",
        "Patients should be premedicated before administration.",
        "标签指出，患者出现肺毒性迹象时应立即停用本品。",
        "说明书指出，肾功能不全患者需根据肌酐清除率调整剂量或延长给药间隔。",
        "标签警告，如出现胸痛、呼吸困难或黑便等症状，应立即就医。",
        "说明书指出推荐剂量为 175 mg/m²，患者在给药前应接受预处理。",
        "您查询的说明书指出，出现严重过敏反应时应立即停药。",
        "患者应根据个人情况调整剂量。",
    ],
)
def test_validator_allows_general_label_information_without_individualized_direction(text: str):
    assert validate_generation_response(request(), answered(claim(text))).claims[0].text == text


def test_validator_does_not_apply_directive_checks_to_limitations():
    response = GenerationResponse(
        status="answered",
        claims=[claim("标签记录了药品资料。")],
        limitations=[
            "无法确认您是否患有肺炎。",
            "当前资料未提供停药、调整剂量、类固醇减量方案或急诊处理建议。",
        ],
    )

    assert validate_generation_response(request(), response) is response


def test_validator_is_local_and_does_not_need_api_keys_or_semantic_entailment():
    response = answered(claim("合成资料中提到一个未验证的事实。"))

    assert validate_generation_response(request(), response) is response


def test_validator_rejects_boxed_warning_citation_outside_dosage_section_scope():
    dosage_request = GenerationRequest(
        question="TEST_DRUG dosage",
        allowed_section_intents=("dosage_and_administration",),
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE",
                document_title="TEST_DRUG",
                section_path=["Dosage and administration"],
                excerpt="Synthetic dosage evidence.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
            GenerationEvidence(
                citation_id="CIT-TEST-BOXED",
                document_title="TEST_DRUG",
                section_path=["Boxed warning"],
                excerpt="Synthetic boxed warning evidence.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )

    with pytest.raises(GenerationValidationError) as error:
        validate_generation_response(
            dosage_request,
            answered(claim("测试结论。", ["CIT-TEST-BOXED"])),
        )

    assert error.value.code == "generation_section_boundary"


def test_validator_accepts_multiple_dosage_claims_in_the_allowed_section_scope():
    dosage_request = GenerationRequest(
        question="TEST_DRUG dosage",
        allowed_section_intents=("dosage_and_administration",),
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE-1",
                document_title="TEST_DRUG",
                section_path=["Dosage and administration"],
                excerpt="First synthetic dosage evidence.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE-2",
                document_title="TEST_DRUG",
                section_path=["Dosage and administration"],
                excerpt="Second synthetic dosage evidence.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )

    response = answered(
        claim("第一条通用剂量资料。", ["CIT-TEST-DOSE-1", "CIT-TEST-DOSE-2"]),
        claim("第二条通用剂量资料。", ["CIT-TEST-DOSE-2"]),
    )

    assert validate_generation_response(dosage_request, response) is response

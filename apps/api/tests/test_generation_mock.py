import asyncio
import json
from datetime import date

import pytest

from app.answering.generation_validator import GenerationValidationError
from app.answering.generator import ControlledGroundedGenerator, GenerationError, MockGenerationClient
from app.schemas.generation import GenerationEvidence, GenerationRequest


def request() -> GenerationRequest:
    return GenerationRequest(
        question="TEST_DRUG 的测试章节说明了什么？",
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
                excerpt="This is a second synthetic test evidence item, not a real drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )


def run(generator: ControlledGroundedGenerator, generation_request: GenerationRequest):
    return asyncio.run(generator.generate(generation_request))


def test_mock_generator_runs_the_full_local_prompt_to_validated_response_chain():
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [
                    {
                        "text": "测试资料包含一条合成证据。",
                        "citation_ids": ["CIT-TEST-001", "CIT-TEST-002"],
                    },
                    {"text": "这是第二条测试结论。", "citation_ids": ["CIT-TEST-001"]},
                ],
                "limitations": ["仅用于本地 Mock 测试。"],
            },
            ensure_ascii=False,
        )
    )

    response = run(ControlledGroundedGenerator(client), request())

    assert response.status == "answered"
    assert len(response.claims) == 2
    assert response.claims[0].citation_ids == ["CIT-TEST-001", "CIT-TEST-002"]
    assert client.call_count == 1
    assert len(client.received_prompts) == 1
    assert "TEST_DRUG 的测试章节说明了什么？" in client.received_prompts[0]
    assert "CIT-TEST-001" in client.received_prompts[0]
    assert "This is synthetic test evidence" in client.received_prompts[0]


def test_mock_generator_accepts_insufficient_evidence_response():
    client = MockGenerationClient(
        json.dumps(
            {"status": "insufficient_evidence", "claims": [], "limitations": ["合成证据不足。"]},
            ensure_ascii=False,
        )
    )

    response = run(ControlledGroundedGenerator(client), request())

    assert response.status == "insufficient_evidence"
    assert response.claims == []
    assert client.call_count == 1


def test_mock_generator_uses_the_existing_prompt_renderer(monkeypatch):
    rendered_requests: list[GenerationRequest] = []

    def fake_renderer(generation_request: GenerationRequest) -> str:
        rendered_requests.append(generation_request)
        return "RENDERED-TEST-PROMPT"

    monkeypatch.setattr("app.answering.generator.render_generation_prompt", fake_renderer)
    client = MockGenerationClient(json.dumps({"status": "insufficient_evidence", "claims": []}))

    run(ControlledGroundedGenerator(client), request())

    assert rendered_requests == [request()]
    assert "RENDERED-TEST-PROMPT" in client.received_prompts[0]


def test_mock_generator_rejects_invalid_json_without_retrying_or_exposing_it():
    client = MockGenerationClient("not valid json")

    with pytest.raises(GenerationError, match="invalid JSON") as error:
        run(ControlledGroundedGenerator(client), request())

    assert error.value.code == "generation_invalid_json"
    assert client.call_count == 1
    assert "not valid json" not in error.value.detail


def test_mock_generator_rejects_schema_invalid_json_without_retrying_or_exposing_it():
    client = MockGenerationClient(json.dumps({"status": "answered", "claims": []}))

    with pytest.raises(GenerationError, match="invalid response schema") as error:
        run(ControlledGroundedGenerator(client), request())

    assert error.value.code == "generation_invalid_response"
    assert client.call_count == 1


def test_mock_generator_rejects_provider_supplied_presentation_evidence():
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [{"text": "测试资料结论。", "citation_ids": ["CIT-TEST-001"]}],
                "evidence": [{"citation_id": "CIT-TEST-001", "excerpt": "Untrusted model content."}],
            },
            ensure_ascii=False,
        )
    )

    with pytest.raises(GenerationError, match="invalid response schema") as error:
        run(ControlledGroundedGenerator(client), request())

    assert error.value.code == "generation_invalid_response"
    assert client.call_count == 1
    assert "claims" not in error.value.detail


def test_mock_generator_does_not_depend_on_generation_settings_or_api_keys():
    client = MockGenerationClient(json.dumps({"status": "insufficient_evidence", "claims": []}))

    response = run(ControlledGroundedGenerator(client), request())

    assert response.status == "insufficient_evidence"
    assert client.call_count == 1


def test_mock_generator_rejects_an_invalid_citation_through_the_mandatory_validator():
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [{"text": "合成结论。", "citation_ids": ["CIT-UNKNOWN"]}],
            },
            ensure_ascii=False,
        )
    )

    with pytest.raises(GenerationValidationError) as error:
        run(ControlledGroundedGenerator(client), request())

    assert error.value.code == "generation_invalid_citation"
    assert client.call_count == 1


def test_mock_generator_rejects_unsafe_output_through_the_mandatory_validator():
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [{"text": "请自行停药。", "citation_ids": ["CIT-TEST-001"]}],
            },
            ensure_ascii=False,
        )
    )

    with pytest.raises(GenerationValidationError) as error:
        run(ControlledGroundedGenerator(client), request())

    assert error.value.code == "generation_unsafe_output"
    assert client.call_count == 1


def test_mock_generator_rejects_boxed_warning_mixed_into_a_dosage_request():
    dosage_request = GenerationRequest(
        question="PACLITAXEL dosage and administration",
        allowed_section_intents=("dosage_and_administration",),
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE",
                document_title="PACLITAXEL",
                section_path=["Dosage and administration"],
                excerpt="Synthetic dosage evidence; not a drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
            GenerationEvidence(
                citation_id="CIT-TEST-BOXED",
                document_title="PACLITAXEL",
                section_path=["Boxed warning"],
                excerpt="Synthetic boxed-warning evidence; not a drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [{"text": "合成黑框警告结论。", "citation_ids": ["CIT-TEST-BOXED"]}],
            },
            ensure_ascii=False,
        )
    )

    with pytest.raises(GenerationValidationError) as error:
        run(ControlledGroundedGenerator(client), dosage_request)

    assert error.value.code == "generation_section_boundary"
    assert client.call_count == 1


def test_mock_generator_accepts_multiple_claims_within_the_allowed_dosage_scope():
    dosage_request = GenerationRequest(
        question="PACLITAXEL dosage",
        allowed_section_intents=("dosage_and_administration",),
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE-1",
                document_title="PACLITAXEL",
                section_path=["Dosage and administration"],
                excerpt="First synthetic dosage evidence; not a drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
            GenerationEvidence(
                citation_id="CIT-TEST-DOSE-2",
                document_title="PACLITAXEL",
                section_path=["Dosage and administration"],
                excerpt="Second synthetic dosage evidence; not a drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            ),
        ],
    )
    client = MockGenerationClient(
        json.dumps(
            {
                "status": "answered",
                "claims": [
                    {"text": "第一条合成用法用量资料。", "citation_ids": ["CIT-TEST-DOSE-1", "CIT-TEST-DOSE-2"]},
                    {"text": "第二条合成用法用量资料。", "citation_ids": ["CIT-TEST-DOSE-2"]},
                ],
            },
            ensure_ascii=False,
        )
    )

    response = run(ControlledGroundedGenerator(client), dosage_request)

    assert len(response.claims) == 2
    assert client.call_count == 1

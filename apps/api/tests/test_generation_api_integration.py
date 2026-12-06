import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.answering.service import generate_evidence
from app.core.config import Settings
from app.db.database import DatabaseHealthcheck
from app.db.models import AnswerStatus, RetrievalStrategy
from app.main import create_app
from app.retrieval.service import EvidenceFilters
from app.schemas.evidence import EvidenceSearchResponse, EvidenceSearchResult
from app.schemas.generation import GeneratedClaim, GenerationResponse
from app.schemas.answers import EvidenceAnswerResponse


class NoDatabase(DatabaseHealthcheck):
    engine = object()

    async def check(self) -> bool:
        return True

    async def dispose(self) -> None:
        return None


class RecordingOrchestrator:
    def __init__(self) -> None:
        self.requests = []
        self.request_ids = []

    async def generate(self, request, *, request_id: str) -> GenerationResponse:
        self.requests.append(request)
        self.request_ids.append(request_id)
        return GenerationResponse(
            status="answered",
            claims=[GeneratedClaim(text="A checked fact.", citation_ids=[request.evidence[0].citation_id])],
        )


class ClosingProvider:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


def _evidence(citation_id: str = "CIT-001") -> EvidenceSearchResult:
    return EvidenceSearchResult(
        citation_id=citation_id,
        score=1.0,
        matched_terms=["contraindications"],
        document_title="TEST_DRUG label",
        organization="Test authority",
        document_type="drug_label",
        version="v1",
        effective_date=date(2026, 1, 1),
        section_path=["Contraindications"],
        page_start=None,
        page_end=None,
        excerpt="Synthetic evidence only.",
        source_url="https://example.invalid/label",
        index_version_id=uuid4(),
    )


def _retrieval(results: list[EvidenceSearchResult]) -> EvidenceSearchResponse:
    return EvidenceSearchResponse(
        request_id="request-001",
        query="TEST_DRUG contraindications",
        retrieval_config={},
        index_version_ids=[uuid4()],
        strategy=RetrievalStrategy.KEYWORD,
        total_candidates=len(results),
        results=results,
    )


def _generation_enabled_route_app(monkeypatch, tmp_path):
    class Counter:
        def __init__(self, artifact_dir) -> None:
            assert artifact_dir == tmp_path

    class ProviderFactory:
        @classmethod
        def from_settings(cls, settings, pricing_snapshot):
            return object()

    class Budget:
        def __init__(self, session_factory, settings) -> None:
            return None

    class Orchestrator:
        def __init__(self, *args, **kwargs) -> None:
            return None

    monkeypatch.setattr("app.main.Qwen35GenerationTokenCounter", Counter)
    monkeypatch.setattr("app.main.SiliconFlowGenerationProvider", ProviderFactory)
    monkeypatch.setattr("app.main.GenerationBudgetService", Budget)
    monkeypatch.setattr("app.main.BudgetedGroundedGenerationOrchestrator", Orchestrator)
    monkeypatch.setattr("app.main.async_sessionmaker", lambda *args, **kwargs: object())
    return create_app(
        settings=Settings(
            _env_file=None,
            generation_enabled=True,
            generation_api_key="test-generation-key",
            generation_tokenizer_artifact_dir=tmp_path,
        ),
        database=NoDatabase(),
    )


def test_generation_route_is_unavailable_without_constructing_components(monkeypatch):
    monkeypatch.setattr(
        "app.main.Qwen35GenerationTokenCounter",
        lambda _: (_ for _ in ()).throw(AssertionError("counter must not load while disabled")),
    )
    app = create_app(settings=Settings(_env_file=None), database=NoDatabase())

    with TestClient(app) as client:
        response = client.post("/api/answers/generate", json={"query": "TEST_DRUG contraindications"})
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "generation_unavailable"
        assert app.state.generation_orchestrator is None


def test_generation_route_serializes_validated_citation_evidence(monkeypatch, tmp_path):
    async def generated_response(*args, **kwargs):
        return GenerationResponse(
            status="answered",
            claims=[GeneratedClaim(text="A checked fact.", citation_ids=["CIT-001"])],
            limitations=["Limited to the retrieved evidence."],
            evidence=[
                {
                    "citation_id": "CIT-001",
                    "document_title": "TEST_DRUG label",
                    "organization": "Test authority",
                    "document_type": "drug_label",
                    "version": "v1",
                    "effective_date": date(2026, 1, 1),
                    "section_path": ["Contraindications"],
                    "page_start": None,
                    "page_end": None,
                    "excerpt": "Selected evidence excerpt.",
                    "source_url": "https://example.invalid/label",
                }
            ],
        )

    monkeypatch.setattr("app.api.answers.generate_evidence", generated_response)
    app = _generation_enabled_route_app(monkeypatch, tmp_path)

    with TestClient(app) as client:
        response = client.post("/api/answers/generate", json={"query": "TEST_DRUG contraindications"})

    assert response.status_code == 200
    assert response.json() == {
        "status": "answered",
        "claims": [{"text": "A checked fact.", "citation_ids": ["CIT-001"]}],
        "limitations": ["Limited to the retrieved evidence."],
        "evidence": [
            {
                "citation_id": "CIT-001",
                "document_title": "TEST_DRUG label",
                "organization": "Test authority",
                "document_type": "drug_label",
                "version": "v1",
                "effective_date": "2026-01-01",
                "section_path": ["Contraindications"],
                "page_start": None,
                "page_end": None,
                "excerpt": "Selected evidence excerpt.",
                "source_url": "https://example.invalid/label",
            }
        ],
    }


def test_generation_route_serializes_empty_evidence_for_controlled_rejection(monkeypatch, tmp_path):
    async def generated_response(*args, **kwargs):
        return GenerationResponse(
            status="insufficient_evidence",
            limitations=["No selected evidence is available."],
        )

    monkeypatch.setattr("app.api.answers.generate_evidence", generated_response)
    app = _generation_enabled_route_app(monkeypatch, tmp_path)

    with TestClient(app) as client:
        response = client.post("/api/answers/generate", json={"query": "TEST_DRUG contraindications"})

    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_evidence"
    assert response.json()["evidence"] == []


def test_generation_components_construct_once_and_close_when_enabled(monkeypatch, tmp_path):
    provider = ClosingProvider()
    calls = {"counter": 0, "provider": 0, "budget": 0, "orchestrator": 0}

    class Counter:
        def __init__(self, artifact_dir) -> None:
            assert artifact_dir == tmp_path
            calls["counter"] += 1

    class ProviderFactory:
        @classmethod
        def from_settings(cls, settings, pricing_snapshot):
            calls["provider"] += 1
            return provider

    class Budget:
        def __init__(self, session_factory, settings) -> None:
            calls["budget"] += 1

    class Orchestrator:
        def __init__(self, *args, **kwargs) -> None:
            calls["orchestrator"] += 1

    monkeypatch.setattr("app.main.Qwen35GenerationTokenCounter", Counter)
    monkeypatch.setattr("app.main.SiliconFlowGenerationProvider", ProviderFactory)
    monkeypatch.setattr("app.main.GenerationBudgetService", Budget)
    monkeypatch.setattr("app.main.BudgetedGroundedGenerationOrchestrator", Orchestrator)
    monkeypatch.setattr("app.main.async_sessionmaker", lambda *args, **kwargs: object())
    settings = Settings(
        _env_file=None,
        generation_enabled=True,
        generation_api_key="test-generation-key",
        generation_tokenizer_artifact_dir=tmp_path,
    )

    with TestClient(create_app(settings=settings, database=NoDatabase())) as client:
        assert client.get("/health").status_code == 200
        assert calls == {"counter": 1, "provider": 1, "budget": 1, "orchestrator": 1}

    assert provider.closed is True


def test_failed_tokenizer_initialization_only_disables_generation(monkeypatch, tmp_path):
    def fail_counter(_):
        raise RuntimeError("invalid artifact bundle")

    async def deterministic_answer(*args, **kwargs):
        return EvidenceAnswerResponse(
            request_id="request-001",
            query="TEST_DRUG 禁忌症",
            status=AnswerStatus.ANSWERED,
            detail="Deterministic path remains available.",
            answer="Checked answer.",
            claims=[],
            retrieval_config={},
            index_version_ids=[],
            strategy=RetrievalStrategy.KEYWORD,
            results=[],
        )

    monkeypatch.setattr("app.main.Qwen35GenerationTokenCounter", fail_counter)
    monkeypatch.setattr("app.api.answers.answer_evidence", deterministic_answer)
    settings = Settings(
        _env_file=None,
        generation_enabled=True,
        generation_api_key="test-generation-key",
        generation_tokenizer_artifact_dir=tmp_path,
    )

    with TestClient(create_app(settings=settings, database=NoDatabase())) as client:
        generation_response = client.post("/api/answers/generate", json={"query": "TEST_DRUG 禁忌症"})
        deterministic_response = client.post("/api/answers", json={"query": "TEST_DRUG 禁忌症"})

    assert generation_response.status_code == 503
    assert generation_response.json()["detail"]["code"] == "generation_unavailable"
    assert deterministic_response.status_code == 200
    assert deterministic_response.json()["answer"] == "Checked answer."


def test_generation_service_uses_only_selected_evidence_and_reuses_request_id(monkeypatch):
    selected = _evidence()
    discarded = _evidence("CIT-OTHER")
    recorder = RecordingOrchestrator()
    audits: list[dict[str, object]] = []

    async def search(*args, **kwargs):
        assert kwargs["record_audit"] is False
        return _retrieval([selected, discarded])

    async def record(*args):
        audits.append({"request_id": args[1], "status": args[3]})

    monkeypatch.setattr("app.answering.service.search_evidence", search)
    monkeypatch.setattr("app.answering.service._select_answer_results", lambda *_: [selected])
    monkeypatch.setattr("app.answering.service._record_answer_audit", record)

    response = asyncio.run(
        generate_evidence(
            SimpleNamespace(),
            "TEST_DRUG 禁忌症",
            EvidenceFilters(None, None, None, None, 10, None),
            "http-request-001",
            recorder,
        )
    )

    assert response.status == "answered"
    assert recorder.request_ids == ["http-request-001"]
    assert [item.citation_id for item in recorder.requests[0].evidence] == ["CIT-001"]
    assert recorder.requests[0].allowed_section_intents == ("contraindications",)
    assert [item.citation_id for item in response.evidence] == ["CIT-001"]
    assert response.evidence[0].excerpt == "Synthetic evidence only."
    assert audits == [{"request_id": "http-request-001", "status": AnswerStatus.ANSWERED}]


def test_generation_service_keeps_new_chinese_section_intent_in_the_shared_request_boundary(monkeypatch):
    selected = _evidence().model_copy(
        update={"citation_id": "CIT-ADVERSE", "section_path": ["Adverse reactions"]}
    )
    recorder = RecordingOrchestrator()

    async def search(*args, **kwargs):
        return _retrieval([selected])

    async def record(*args):
        return None

    monkeypatch.setattr("app.answering.service.search_evidence", search)
    monkeypatch.setattr("app.answering.service._select_answer_results", lambda *_: [selected])
    monkeypatch.setattr("app.answering.service._record_answer_audit", record)

    response = asyncio.run(
        generate_evidence(
            SimpleNamespace(),
            "ARTHROTEC 有什么副作用",
            EvidenceFilters(None, None, None, None, 10, None),
            "http-request-adverse-reactions",
            recorder,
        )
    )

    assert response.status == "answered"
    assert recorder.requests[0].allowed_section_intents == ("adverse_reactions",)


def test_generation_service_exposes_only_referenced_selected_evidence_in_claim_order(monkeypatch):
    first = _evidence("CIT-FIRST").model_copy(update={"excerpt": "<p>First selected evidence.</p>"})
    second = _evidence("CIT-SECOND").model_copy(update={"excerpt": "<p>Second selected evidence.</p>"})
    unused = _evidence("CIT-UNUSED")
    audits: list[dict[str, object]] = []

    async def search(*args, **kwargs):
        return _retrieval([first, second, unused])

    async def record(*args):
        audits.append({"request_id": args[1], "status": args[3]})

    class ValidatorBypassingOrchestrator:
        async def generate(self, request, *, request_id: str) -> GenerationResponse:
            return GenerationResponse(
                status="answered",
                claims=[
                    GeneratedClaim(text="Second evidence first.", citation_ids=["CIT-SECOND"]),
                    GeneratedClaim(
                        text="First and second evidence.",
                        citation_ids=["CIT-FIRST", "CIT-SECOND", "CIT-UNKNOWN"],
                    ),
                ],
            )

    monkeypatch.setattr("app.answering.service.search_evidence", search)
    monkeypatch.setattr("app.answering.service._select_answer_results", lambda *_: [first, second, unused])
    monkeypatch.setattr("app.answering.service._record_answer_audit", record)

    response = asyncio.run(
        generate_evidence(
            SimpleNamespace(),
            "TEST_DRUG contraindications",
            EvidenceFilters(None, None, None, None, 10, None),
            "http-request-evidence",
            ValidatorBypassingOrchestrator(),
        )
    )

    assert [item.citation_id for item in response.evidence] == ["CIT-SECOND", "CIT-FIRST"]
    assert [item.excerpt for item in response.evidence] == ["Second selected evidence.", "First selected evidence."]
    assert "CIT-UNUSED" not in [item.citation_id for item in response.evidence]
    assert audits == [{"request_id": "http-request-evidence", "status": AnswerStatus.ANSWERED}]


def test_generation_service_returns_controlled_rejection_without_dispatch(monkeypatch):
    recorder = RecordingOrchestrator()
    audits: list[dict[str, object]] = []

    async def record(*args):
        audits.append({"request_id": args[1], "status": args[3]})

    monkeypatch.setattr("app.answering.service._record_answer_audit", record)

    response = asyncio.run(
        generate_evidence(
            SimpleNamespace(),
            "患者肾功能不全，TEST_DRUG 剂量如何调整？",
            EvidenceFilters(None, None, None, None, 10, None),
            "http-request-out-of-scope",
            recorder,
        )
    )

    assert response.status == "insufficient_evidence"
    assert response.evidence == []
    assert recorder.requests == []
    assert audits == [{"request_id": "http-request-out-of-scope", "status": AnswerStatus.OUT_OF_SCOPE}]


def test_generation_service_rejects_missing_evidence_without_dispatch(monkeypatch):
    recorder = RecordingOrchestrator()
    audits: list[dict[str, object]] = []

    async def search(*args, **kwargs):
        return _retrieval([])

    async def record(*args):
        audits.append({"request_id": args[1], "status": args[3]})

    monkeypatch.setattr("app.answering.service.search_evidence", search)
    monkeypatch.setattr("app.answering.service._record_answer_audit", record)

    response = asyncio.run(
        generate_evidence(
            SimpleNamespace(),
            "TEST_DRUG 禁忌症",
            EvidenceFilters(None, None, None, None, 10, None),
            "http-request-empty",
            recorder,
        )
    )

    assert response.status == "insufficient_evidence"
    assert recorder.requests == []
    assert audits == [{"request_id": "http-request-empty", "status": AnswerStatus.INSUFFICIENT_EVIDENCE}]

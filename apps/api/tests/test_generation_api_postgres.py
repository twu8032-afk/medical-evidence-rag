"""PostgreSQL acceptance coverage for the controlled generation API route.

This test is deliberately opt-in through the standard ``test_database_url``
fixture.  It uses the real application lifespan, database schema, retrieval
path, local Qwen tokenizer integrity checks, budget transactions, and
validator.  The only substituted boundary is the external provider transport.
"""

import asyncio
import json
import re

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.answering.generation_orchestrator import GenerationProviderResult
from app.answering.generation_pricing import (
    GenerationUsage,
    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
)
from app.core.config import Settings
from app.db.database import SqlAlchemyDatabase
from app.db.models import (
    GenerationBillingStatus,
    GenerationBudgetPeriod,
    GenerationCall,
    GenerationExecutionStatus,
    QueryAudit,
)
from app.main import create_app


ARTIFACT_DIR = r"D:\MODEL_ARTIFACTS\Qwen3.5-35B-A3B\2508b2437e382c605eb0fc52b83f5545960f6b4a"


class FakeProvider:
    """A no-network provider that derives its allowed citation from the request."""

    def __init__(self) -> None:
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        citation = re.search(r'"citation_id":"([^"]+)"', request.messages[0].content)
        assert citation is not None
        raw_content = json.dumps(
            {
                "status": "answered",
                "claims": [
                    {
                        "text": "资料将对活性成分或任一辅料有严重超敏反应列为禁忌症。",
                        "citation_ids": [citation.group(1)],
                    }
                ],
            },
            ensure_ascii=False,
        )
        return GenerationProviderResult(
            raw_content=raw_content,
            usage=GenerationUsage(
                prompt_tokens=180,
                cached_input_tokens=0,
                completion_tokens=24,
                reasoning_tokens=0,
            ),
            pricing_snapshot=SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
            provider_request_id="task81-fake-provider-request",
            latency_ms=7,
            trace_id="task81-fake-trace",
        )


def _document_payload() -> dict[str, str]:
    return {
        "source_file_path": "alpanin/2024.03.md",
        "title": "阿尔法宁片说明书（虚构演示资料）",
        "organization": "示例药品资料中心",
        "document_type": "drug_label",
        "source_url": "https://example.invalid/documents/alpanin-task81",
        "license_notice": "虚构演示资料，仅用于自动化测试和产品演示。",
        "version_label": "2024.03",
        "effective_date": "2024-03-01",
        "language": "zh-CN",
    }


async def _load_persisted_records(database_url: str, request_id: str):
    engine = create_async_engine(database_url)
    try:
        session_factory = async_sessionmaker(engine)
        async with session_factory() as session:
            audits = list(await session.scalars(select(QueryAudit).where(QueryAudit.request_id == request_id)))
            call = await session.scalar(select(GenerationCall).where(GenerationCall.request_id == request_id))
            assert call is not None
            period = await session.get(GenerationBudgetPeriod, call.budget_period_id)
            assert period is not None
            generation_call_count = await session.scalar(select(func.count()).select_from(GenerationCall))
        return audits, call, period, generation_call_count
    finally:
        await engine.dispose()


def test_generation_route_persists_validated_call_and_single_audit_with_real_postgres(
    database_engine,
    test_database_url,
    monkeypatch,
):
    """Exercise API -> retrieval -> tokenizer -> budget -> Fake Provider -> validator -> PG."""

    provider = FakeProvider()

    class ProviderFactory:
        @classmethod
        def from_settings(cls, settings, pricing_snapshot):
            assert settings.generation_enabled is True
            assert pricing_snapshot == SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01
            return provider

    monkeypatch.setattr("app.main.SiliconFlowGenerationProvider", ProviderFactory)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    settings = Settings(
        _env_file=None,
        generation_enabled=True,
        generation_api_key="task81-fake-generation-key",
        generation_tokenizer_artifact_dir=ARTIFACT_DIR,
    )
    request_id = "task81-generation-api-request"

    with TestClient(create_app(settings=settings, database=SqlAlchemyDatabase(test_database_url))) as client:
        imported = client.post("/api/documents", json=_document_payload())
        assert imported.status_code == 201

        response = client.post(
            "/api/answers/generate",
            json={"query": "阿尔法宁片有哪些禁忌症？", "document_type": "drug_label"},
            headers={"X-Request-ID": request_id},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "answered"
    assert len(payload["claims"]) == 1
    assert provider.requests and len(provider.requests) == 1

    audits, call, period, generation_call_count = asyncio.run(_load_persisted_records(test_database_url, request_id))
    assert len(audits) == 1
    assert audits[0].request_id == request_id
    assert call.request_id == request_id
    assert generation_call_count == 1
    assert call.execution_status == GenerationExecutionStatus.SUCCEEDED
    assert call.billing_status == GenerationBillingStatus.SETTLED
    assert call.provider_request_id == "task81-fake-provider-request"
    assert call.input_tokens == 180
    assert call.output_tokens == 24
    assert call.reasoning_tokens == 0
    assert call.actual_micro_usd is not None
    assert call.reserved_micro_usd >= call.actual_micro_usd
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == call.actual_micro_usd
    assert "reasoning_content" not in GenerationCall.__table__.columns
    assert "reasoning_content" not in payload

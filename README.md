# Medical Evidence Retrieval Assistant

Job-portfolio v1 is a traceable OpenFDA drug-label verification workbench for healthcare professionals. It demonstrates a bounded, non-clinical evidence-review workflow over five authorized OpenFDA records and 264 chunks: keyword retrieval, source citations, version/effective-date metadata, controlled insufficient-evidence responses, out-of-scope refusal, and explicit service-failure handling.

This is not a clinical decision engine, medical advice service, or complete drug knowledge base. The current user-facing default is `keyword`. Vector and RRF remain internal evaluation strategies because the retrieval quality gate is `FAIL / HOLD`; they are not exposed as ordinary frontend controls. The demo does not expand beyond the five-record pilot, import the remaining OpenFDA archives, or claim clinical validation.

## Traceable Evidence Schema

The database now reserves an auditable evidence chain:

```text
SourceDocument -> DocumentVersion -> Section -> Chunk -> citation_id
```

`source_documents` represents the stable source identity. Each newly obtained source file is a separate append-only `document_versions` record; historical versions are never silently replaced. `sections` preserve the document structure, and immutable `chunks` carry globally unique `citation_id` values for retrieval and audit. A database composite foreign key prevents a chunk from being attached to a section from another document version.

`index_versions`, `index_document_versions`, `chunk_embeddings`, `ingestion_jobs`, `evaluation_cases`, and `query_audits` provide ingestion, index publication, evaluation, and query traceability. A vector index freezes its published document-version membership and stores each embedding with its input hash, provider request identifier, latency, and token usage. Published index versions and their snapshot records are database-immutable. Search only considers published document versions and records every request, including insufficient-evidence results, in `query_audits`.

Deterministic, fictional Markdown source fixtures remain in `apps/api/fixtures/alpanin/` for isolated regression tests. The portfolio demo itself uses the controlled OpenFDA pilot already present in the local database; the fictional fixtures are not presented as real medical evidence in the UI.

## Traceable Markdown Import

The first executable ingestion path accepts only controlled fixture Markdown files. It calculates the source SHA-256, rejects duplicate content for the same source, parses explicit page markers and heading structure, and creates one immutable document version, section set, chunk set, ingestion audit record, and keyword-baseline index version in a database transaction. A failed parse leaves the source evidence tables unchanged while retaining a failed ingestion record with an error code.

Use the API to import the fictional fixture:

```powershell
$body = @{
  source_file_path = "alpanin/2024.03.md"
  title = "阿尔法宁片说明书（虚构演示资料）"
  organization = "示例药品资料中心"
  document_type = "drug_label"
  source_url = "https://example.invalid/documents/alpanin"
  license_notice = "虚构演示资料，仅用于自动化测试和产品演示。"
  version_label = "2024.03"
  effective_date = "2024-03-01"
  language = "zh-CN"
} | ConvertTo-Json
Invoke-RestMethod http://localhost:8000/api/documents -Method Post -ContentType "application/json" -Body $body
```

Then query the returned task through `GET /api/ingestions/{ingestion_id}`. This is intentionally a synchronous, fixture-only API for the first closed loop. File uploads, PDF/OCR parsing, external model calls, and background workers remain outside this stage.

## Evidence Retrieval

After importing published sources, retrieve the matching original text through `GET /api/evidence/search`. It accepts `query` plus optional `document_type`, `organization`, `version`, `effective_date`, and `limit` (1-20) filters. The default `strategy=keyword` first filters rows in PostgreSQL, then ranks candidate chunks using observable keyword matches. `strategy=vector` uses a complete published vector-index snapshot, embeds the query with the exact provider/model/dimension configuration recorded for that snapshot, applies the same metadata filters, and ranks the remaining chunks by exact cosine distance. An optional `index_version_id` selects one specific published snapshot. Both modes return scores, source metadata, and the exact citation ID; neither generates a medical conclusion.

Use `GET /api/citations/{citation_id}` to retrieve the cited chunk, its section context, document version, effective date, page range, source URL, and license notice. The Vue workbench calls these endpoints directly and only lets users expand context that belongs to a published source.

The retrieval paths are intentionally limited: this is not a clinical decision engine. The vector path uses exact cosine ranking only. The configured 4096-dimensional representation cannot use a standard pgvector HNSW index, so the service does not claim ANN performance. PDF/OCR ingestion, production source acquisition, and real-file uploads remain outside this MVP closed loop.

## Constrained Evidence Answers

`POST /api/answers` is the MVP's controlled question-answering path. It screens individualized dosing, prescribing, treatment decisions, diagnosis, and emergency triage before retrieval; these requests return `out_of_scope` without retrieving evidence. For in-scope questions, the service retrieves only published evidence, creates a deterministic source-checking summary from the selected excerpts, and validates that every displayed claim cites an ID from that same retrieval result.

The initial composer is deliberately deterministic (`evidence-bound-composer-v1`) instead of an unverified external generation provider. Each answer audit records the safety decision, retrieval configuration, selected citation IDs, citation-validation result, latency, and model configuration in `query_audits`. A question explicitly comparing multiple versions returns `conflicting_sources`: matching source versions are displayed by version and effective date, without being merged into a medical recommendation.

## Evaluation Baseline

The repository contains `apps/api/fixtures/evaluation/demo-baseline-v1.json`, a versioned six-case regression dataset covering fact retrieval, terminology retrieval, multi-evidence retrieval, no-answer handling, version differences, and out-of-scope requests. Its source fixtures are fictional and deliberately small. Every run is marked `demo-baseline` and `not_for_clinical_validation`; it verifies product behavior and retrieval regressions, not clinical quality or medical validity.

Before creating a real-source pilot dataset, follow the [authorized-source evaluation annotation protocol](docs/evaluation-annotation-protocol.md). It keeps source snapshots, independent human review, and clinical-validation boundaries explicit.

The first real-source annotation work package is [the ClinicalTrials registration pilot](docs/evaluation-pilots/clinicaltrials-registration-pilot-v1.md). It is deliberately a non-runnable draft: all 12 cases await human annotation and independent review before any approved evaluation manifest is created.

Create a run after importing both fictional versions:

```powershell
Invoke-RestMethod http://localhost:8000/api/evaluations/runs -Method Post -ContentType application/json -Body '{"dataset_name":"demo-baseline","dataset_version":"v1","strategy":"keyword"}'
```

The response returns a persisted run ID. Inspect all per-case results with `GET /api/evaluations/runs/{run_id}` and retrieve an archive-friendly Markdown report with `GET /api/evaluations/runs/{run_id}/report`. A run captures its dataset/version/scope, strategy, index selection, code revision, per-case returned citation IDs, status outcomes, latency, cost, and aggregate metrics. Evaluation requests intentionally do not write to `query_audits`, which remains the audit trail for user requests.

The report includes `Recall@K`, MRR, nDCG@K, citation precision and coverage, answer-status accuracy, refusal accuracy, P50/P95 latency, and cost. Citation rank metrics exclude no-answer and out-of-scope cases; those cases contribute to status/refusal accuracy instead. The CLI offers the keyword baseline locally:

```powershell
uv run --project apps/api python -m app.evaluation.cli --strategy keyword
```

`rrf` is available only through the evaluation API as an explicit experiment combining keyword and vector rankings with `rrf_k=60`; it does not change the default user-facing keyword strategy. It requires a configured embedding provider and a compatible published vector snapshot. Cross-Encoder reranking remains deferred until a trusted model, Chinese-language validation set, deployment method, latency budget, and cost envelope are chosen. PostgreSQL full-text search is also deferred: the current corpus is Chinese and has no validated tokenizer/segmentation design, so it would be misleading to treat the default PostgreSQL English FTS behavior as a quality benchmark.

The current decision is therefore to retain `keyword` as the default MVP retrieval strategy. It is observable, low-cost, and sufficient for the fictional regression baseline; a real production default requires an authorized, human-annotated clinical evaluation set (50-100 or more cases), representative source coverage, and side-by-side experiments under the same frozen index and metadata filters.

## Vector Index Publication

Configure `EMBEDDING_API_KEY` only in the local `.env` file or runtime environment. The key is never stored in the database or repository. `POST /api/indexes/vector` accepts a unique `label` and optional published `document_version_ids`; without IDs it snapshots every currently published version. A provider failure leaves the new index marked `failed` and does not alter any published index.

The configured embedding model returns 4096-dimensional vectors. pgvector cannot create a standard HNSW index at that dimension, so semantic retrieval uses exact cosine ranking over the strictly filtered published snapshot and does not claim ANN performance. Each query audit records the selected snapshot, retrieval configuration, and embedding configuration. Snapshot members and embeddings cannot be appended after publication, and an embedding cannot refer to a chunk outside its frozen document-version membership.

## Job-Portfolio Demo

The client is a document verification workbench for healthcare professionals. It uses the five-record OpenFDA pilot to demonstrate controlled result states:

- A published-evidence search for ARTHROTEC, bupropion, PACLITAXEL, Bleomycin, and Amikacin Sulfate with a stable citation, document version, effective date, section, and expandable source context.
- An insufficient-evidence response that does not claim the information is medically absent.
- A constrained, citation-bound source summary for in-scope questions.
- An out-of-scope response for individualized dosing, prescribing, diagnosis, treatment, or urgent triage requests.
- A version-comparison state that keeps source versions separate instead of synthesizing medical advice.

The client uses the real answer, evidence, and citation APIs, rather than local mock evidence. It displays retrieved OpenFDA source material for verification and does not turn that material into an individualized recommendation. OpenFDA's own unvalidated-data and responsible-use disclaimers remain part of the source review boundary.

## Run with Docker Compose

1. Copy `.env.example` to `.env` and replace the local database password if needed.
2. Run `docker compose up --build`.
3. Open `http://localhost:5173`, confirm the page shows `服务已连接`, and verify both `http://localhost:8000/health` and `http://localhost:8000/api/health` return a connected database status.

The API applies Alembic migrations before it starts. The first revision enables `pgvector`; the Compose database also initializes the extension for direct database access. Data is stored in the `postgres_data` Docker volume.

## Local Development

Run PostgreSQL with `docker compose up db`, then start the API:

```powershell
Set-Location apps/api
uv run --project . --extra dev uvicorn app.main:app --reload --port 8000
```

In a separate terminal, start the client:

```powershell
Set-Location apps/web
npm install
npm run dev
```

Apply schema changes manually when running the API outside Compose:

```powershell
Set-Location apps/api
uv run alembic upgrade head
```

Or, from the repository root:

```powershell
uv run --project apps/api alembic --config apps/api/alembic.ini upgrade head
```

## Database Test Harness

Integration tests use only the dedicated `medical_rag_test` database. Set `TEST_DATABASE_URL` in `.env` (the default is included in `.env.example`) and ensure its database name remains exactly `medical_rag_test`. The harness refuses any other database name, creates the test database when needed, applies Alembic migrations, and resets the `public` schema before the test session. It must never point at the development `medical_rag` database.

Run the data-model tests from the repository root:

```powershell
uv run --project apps/api --extra dev pytest apps/api/tests/test_database_harness.py apps/api/tests/test_traceable_data_model.py -q
```

## Verification

```powershell
pytest -q
Set-Location apps/api; uv run --project . --extra dev pytest
Set-Location ../web; npm run test; npm run build; npm run test:e2e
docker compose config
```

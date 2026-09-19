# Medical Evidence Retrieval Assistant

MVP-0 runtime scaffold for a traceable medicine leaflet and clinical guideline evidence retrieval assistant. This stage provides the Vue client, FastAPI health endpoint, PostgreSQL with pgvector, and automated smoke checks. It does not yet import source documents or generate medical answers.

## Traceable Evidence Schema

The database now reserves an auditable evidence chain:

```text
SourceDocument -> DocumentVersion -> Section -> Chunk -> citation_id
```

`source_documents` represents the stable source identity. Each newly obtained source file is a separate append-only `document_versions` record; historical versions are never silently replaced. `sections` preserve the document structure, and immutable `chunks` carry globally unique `citation_id` values for retrieval and audit. A database composite foreign key prevents a chunk from being attached to a section from another document version.

`index_versions`, `ingestion_jobs`, `evaluation_cases`, and `query_audits` are also present for future ingestion, index publication, evaluation, and query traceability. This stage defines the storage contract only; it does not add document-import or search endpoints.

Deterministic, fictional Markdown source fixtures live in `apps/api/fixtures/alpanin/`. They deliberately include two historical versions so future import and retrieval tests can exercise version differences without using medical source material.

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

## MVP-0 Demo

The client is a document verification workbench for healthcare professionals. It uses clearly labelled fictional material to demonstrate four controlled result states:

- A contraindication check with a stable citation, document version, effective date, section, page number, and expandable source context.
- Source-version differences displayed side by side without merging them into a medical recommendation.
- An insufficient-evidence response that does not claim the information is medically absent.
- An out-of-scope response for individualized dosing or treatment decisions.

The client uses a local mock evidence adapter in this stage. Its `AnswerResponse`, `Citation`, and filter contracts are intended to be retained when the real evidence and answer APIs are implemented.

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

# Medical Evidence Retrieval Assistant

MVP-0 runtime scaffold for a traceable medicine leaflet and clinical guideline evidence retrieval assistant. This stage provides the Vue client, FastAPI health endpoint, PostgreSQL with pgvector, and automated smoke checks. It does not yet import source documents or generate medical answers.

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

## Verification

```powershell
pytest -q
Set-Location apps/api; uv run --project . --extra dev pytest
Set-Location ../web; npm run test; npm run build; npm run test:e2e
docker compose config
```

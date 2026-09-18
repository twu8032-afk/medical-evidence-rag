# Medical Evidence Retrieval Assistant

MVP-0 runtime scaffold for a traceable medicine leaflet and clinical guideline evidence retrieval assistant. This stage provides the Vue client, FastAPI health endpoint, PostgreSQL with pgvector, and automated smoke checks. It does not yet import source documents or generate medical answers.

## Run with Docker Compose

1. Copy `.env.example` to `.env` and replace the local database password if needed.
2. Run `docker compose up --build`.
3. Open `http://localhost:5173` and verify `http://localhost:8000/api/health` returns a connected database status.

The Compose database initializes the `vector` extension. Its data is stored in the `postgres_data` Docker volume.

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

## Verification

```powershell
pytest -q
Set-Location apps/api; uv run --project . --extra dev pytest
Set-Location ../web; npm run test; npm run build; npm run test:e2e
docker compose config
```

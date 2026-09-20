"""Restricted import route for checksum-pinned ClinicalTrials.gov pilot data."""

from fastapi import APIRouter, HTTPException, Request, status

from app.ingestion.service import DocumentImportError, import_clinical_trial_document
from app.registry.catalog import SourceRegistryError, load_source_registry
from app.registry.pilot import PilotSelectionError, load_pilot_selection
from app.schemas.clinical_trials import ClinicalTrialImportRequest, ClinicalTrialImportResponse


router = APIRouter(tags=["clinical-trials"])


def _pilot_record(request: Request, nct_id: str):
    settings = request.app.state.settings
    try:
        registry_entries = load_source_registry(
            settings.source_registry_manifest_path,
            registry_root=settings.source_registry_root,
        )
        pilot = load_pilot_selection(
            settings.source_pilot_manifest_path,
            registry_entries,
            registry_root=settings.source_registry_root,
        )
    except (SourceRegistryError, PilotSelectionError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "source_registry_unavailable", "message": str(error)},
        ) from error
    return next((record for record in pilot.records if record.nct_id == nct_id), None)


@router.post("/clinical-trials/imports", response_model=ClinicalTrialImportResponse, status_code=status.HTTP_201_CREATED)
async def import_clinical_trial(
    payload: ClinicalTrialImportRequest,
    request: Request,
) -> ClinicalTrialImportResponse:
    pilot_record = _pilot_record(request, payload.nct_id)
    if pilot_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The requested NCT ID is not part of the frozen authorized pilot.",
        )
    source_path = (request.app.state.settings.source_registry_root / pilot_record.local_path).resolve()
    try:
        source_bytes = source_path.read_bytes()
    except OSError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "source_file_unavailable", "message": "The selected pilot source file is unavailable."},
        ) from error
    try:
        imported = await import_clinical_trial_document(
            request.app.state.database.engine,
            pilot_record,
            source_bytes,
        )
    except DocumentImportError as error:
        response_status = status.HTTP_409_CONFLICT if error.code == "duplicate_file" else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(
            status_code=response_status,
            detail={"code": error.code, "message": error.detail, "ingestion_id": str(error.ingestion_id)},
        ) from error
    return ClinicalTrialImportResponse(
        **imported.__dict__,
        nct_id=pilot_record.nct_id,
        request_id=request.state.request_id,
    )

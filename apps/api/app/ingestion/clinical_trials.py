"""Parse ClinicalTrials.gov JSON into source-faithful structured evidence."""

from dataclasses import dataclass
import json


PARSER_VERSION = "clinicaltrials-json-v1"


class ClinicalTrialIngestionError(ValueError):
    """Raised when a ClinicalTrials.gov record cannot be traced safely."""


@dataclass(frozen=True)
class ClinicalTrialChunk:
    section_path: tuple[str, ...]
    text: str
    source_locator: dict[str, object]


@dataclass(frozen=True)
class ClinicalTrialRecord:
    nct_id: str
    title: str
    organization: str
    last_updated: str
    chunks: tuple[ClinicalTrialChunk, ...]


def _string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _append(chunks: list[ClinicalTrialChunk], heading: str, text: str | None, module: str, field: str) -> None:
    if text:
        chunks.append(
            ClinicalTrialChunk(
                section_path=(heading,),
                text=text,
                source_locator={"module": module, "field": field},
            )
        )


def _join_values(values: list[object]) -> str | None:
    text = "; ".join(item for item in (_string(value) for value in values) if item)
    return text or None


def parse_clinical_trial_document(source_bytes: bytes) -> ClinicalTrialRecord:
    """Convert selected protocol fields to chunks without deriving medical claims."""
    try:
        payload = json.loads(source_bytes.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise ClinicalTrialIngestionError("ClinicalTrials.gov JSON must be UTF-8 encoded.") from error
    except json.JSONDecodeError as error:
        raise ClinicalTrialIngestionError("ClinicalTrials.gov source is not valid JSON.") from error
    if not isinstance(payload, dict):
        raise ClinicalTrialIngestionError("ClinicalTrials.gov source root must be an object.")

    protocol = _object(payload.get("protocolSection"))
    identification = _object(protocol.get("identificationModule"))
    status = _object(protocol.get("statusModule"))
    organization = _object(identification.get("organization"))
    nct_id = _string(identification.get("nctId"))
    title = _string(identification.get("briefTitle")) or _string(identification.get("officialTitle"))
    last_updated = _string(_object(status.get("lastUpdatePostDateStruct")).get("date"))
    if not nct_id or not title or not last_updated:
        raise ClinicalTrialIngestionError("ClinicalTrials.gov record requires nctId, title, and lastUpdatePostDateStruct.date.")

    chunks: list[ClinicalTrialChunk] = []
    study_type = _string(_object(protocol.get("designModule")).get("studyType"))
    phases = _join_values(_list(_object(protocol.get("designModule")).get("phases")))
    identity_lines = [f"NCT ID: {nct_id}", f"Title: {title}"]
    if official_title := _string(identification.get("officialTitle")):
        identity_lines.append(f"Official title: {official_title}")
    if overall_status := _string(status.get("overallStatus")):
        identity_lines.append(f"Overall status: {overall_status}")
    if study_type:
        identity_lines.append(f"Study type: {study_type}")
    if phases:
        identity_lines.append(f"Phase: {phases}")
    _append(chunks, "Study record", "\n".join(identity_lines), "identificationModule", "study-record")

    description = _object(protocol.get("descriptionModule"))
    _append(chunks, "Brief summary", _string(description.get("briefSummary")), "descriptionModule", "briefSummary")
    _append(
        chunks,
        "Detailed description",
        _string(description.get("detailedDescription")),
        "descriptionModule",
        "detailedDescription",
    )
    _append(chunks, "Conditions", _join_values(_list(_object(protocol.get("conditionsModule")).get("conditions"))), "conditionsModule", "conditions")

    design = _object(protocol.get("designModule"))
    design_info = _object(design.get("designInfo"))
    design_lines = [
        f"Allocation: {value}"
        for value in (
            _string(design_info.get("allocation")),
            _string(design_info.get("interventionModel")),
            _string(design_info.get("primaryPurpose")),
        )
    ]
    if enrollment := _object(design.get("enrollmentInfo")):
        if count := enrollment.get("count"):
            design_lines.append(f"Enrollment: {count}")
    _append(chunks, "Study design", "\n".join(design_lines) or None, "designModule", "designInfo")

    interventions = _object(protocol.get("armsInterventionsModule"))
    for index, intervention in enumerate(_list(interventions.get("interventions")), start=1):
        item = _object(intervention)
        lines = [
            value
            for value in (
                _string(item.get("type")),
                _string(item.get("name")),
                _string(item.get("description")),
            )
            if value
        ]
        _append(chunks, "Interventions", "\n".join(lines) or None, "armsInterventionsModule", f"interventions[{index}]")

    outcomes = _object(protocol.get("outcomesModule"))
    for outcome_type, heading in (("primaryOutcomes", "Primary outcomes"), ("secondaryOutcomes", "Secondary outcomes")):
        for index, outcome in enumerate(_list(outcomes.get(outcome_type)), start=1):
            item = _object(outcome)
            lines = [value for value in (_string(item.get("measure")), _string(item.get("timeFrame"))) if value]
            _append(chunks, heading, "\n".join(lines) or None, "outcomesModule", f"{outcome_type}[{index}]")

    eligibility = _object(protocol.get("eligibilityModule"))
    _append(
        chunks,
        "Eligibility",
        _string(eligibility.get("eligibilityCriteria")),
        "eligibilityModule",
        "eligibilityCriteria",
    )
    if not chunks:
        raise ClinicalTrialIngestionError("ClinicalTrials.gov record contains no retrievable protocol fields.")
    return ClinicalTrialRecord(
        nct_id=nct_id,
        title=title,
        organization=_string(organization.get("fullName")) or "ClinicalTrials.gov",
        last_updated=last_updated,
        chunks=tuple(chunks),
    )

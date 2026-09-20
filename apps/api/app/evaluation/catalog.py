"""Load and validate frozen evaluation dataset manifests."""

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re

from app.db.models import AnswerStatus


DATASETS_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "evaluation"
DEMO_SCOPE = "demo-baseline"
AUTHORIZED_SOURCE_EVALUATION_SCOPE = "authorized-source-evaluation"
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


class EvaluationDatasetError(ValueError):
    """Raised when an evaluation manifest cannot be used reproducibly."""


@dataclass(frozen=True)
class EvaluationDatasetCase:
    question: str
    category: str
    expected_status: AnswerStatus
    expected_answer: str | None
    evidence_selectors: tuple[dict[str, object], ...]
    filters: dict[str, object]
    notes: str | None
    annotator_id: str | None
    reviewer_id: str | None
    reviewed_on: date | None
    review_status: str | None


@dataclass(frozen=True)
class EvaluationDataset:
    name: str
    version: str
    scope: str
    annotation_version: str
    annotation_protocol_version: str | None
    not_for_clinical_validation: bool
    source_snapshot: dict[str, object] | None
    quality_gate: dict[str, object] | None
    cases: tuple[EvaluationDatasetCase, ...]


def _require_string(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise EvaluationDatasetError(f"Dataset field '{field}' must be a non-empty string.")
    return value


def _source_selector_is_valid(selector: dict[str, object]) -> bool:
    page = selector.get("page")
    source_locator = selector.get("source_locator")
    has_page = isinstance(page, int) and page >= 0
    has_locator = isinstance(source_locator, dict) and bool(source_locator)
    return has_page != has_locator


def _case_from_payload(payload: object, requires_human_review: bool) -> EvaluationDatasetCase:
    if not isinstance(payload, dict):
        raise EvaluationDatasetError("Every evaluation case must be an object.")
    try:
        expected_status = AnswerStatus(_require_string(payload, "expected_status"))
    except ValueError as error:
        raise EvaluationDatasetError("Evaluation case has an unsupported expected_status.") from error

    evidence_selectors = payload.get("evidence_selectors", [])
    if not isinstance(evidence_selectors, list) or not all(
        isinstance(selector, dict)
        and isinstance(selector.get("version"), str)
        and isinstance(selector.get("section"), str)
        and isinstance(selector.get("grade"), int)
        and 0 <= selector["grade"] <= 3
        and _source_selector_is_valid(selector)
        for selector in evidence_selectors
    ):
        raise EvaluationDatasetError(
            "evidence_selectors must identify version, section, exactly one of page or source_locator, and a relevance grade from 0 through 3."
        )
    filters = payload.get("filters", {})
    if not isinstance(filters, dict):
        raise EvaluationDatasetError("filters must be an object.")
    expected_answer = payload.get("expected_answer")
    if expected_answer is not None and not isinstance(expected_answer, str):
        raise EvaluationDatasetError("expected_answer must be a string or null.")
    notes = payload.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise EvaluationDatasetError("notes must be a string or null.")
    if expected_status in {AnswerStatus.INSUFFICIENT_EVIDENCE, AnswerStatus.OUT_OF_SCOPE} and evidence_selectors:
        raise EvaluationDatasetError("Refusal and no-answer cases may not require citations.")
    annotator_id = payload.get("annotator_id")
    reviewer_id = payload.get("reviewer_id")
    reviewed_on = payload.get("reviewed_on")
    review_status = payload.get("review_status")
    if requires_human_review:
        if not all(isinstance(value, str) and value.strip() for value in (annotator_id, reviewer_id, reviewed_on, review_status)):
            raise EvaluationDatasetError("Authorized-source cases require annotator_id, reviewer_id, reviewed_on, and review_status.")
        if annotator_id == reviewer_id:
            raise EvaluationDatasetError("Authorized-source cases require an independent reviewer.")
        if review_status != "approved":
            raise EvaluationDatasetError("Authorized-source cases must be approved before evaluation.")
        try:
            reviewed_date = date.fromisoformat(reviewed_on)
        except ValueError as error:
            raise EvaluationDatasetError("reviewed_on must use ISO date format YYYY-MM-DD.") from error
    else:
        if any(value is not None for value in (annotator_id, reviewer_id, reviewed_on, review_status)):
            raise EvaluationDatasetError("Only authorized-source datasets may include human-review fields.")
        reviewed_date = None

    return EvaluationDatasetCase(
        question=_require_string(payload, "question"),
        category=_require_string(payload, "category"),
        expected_status=expected_status,
        expected_answer=expected_answer,
        evidence_selectors=tuple(dict(selector) for selector in evidence_selectors),
        filters=dict(filters),
        notes=notes,
        annotator_id=annotator_id if isinstance(annotator_id, str) else None,
        reviewer_id=reviewer_id if isinstance(reviewer_id, str) else None,
        reviewed_on=reviewed_date,
        review_status=review_status if isinstance(review_status, str) else None,
    )


def _governance_from_payload(payload: dict[str, object], scope: str) -> tuple[str | None, dict[str, object] | None, dict[str, object] | None]:
    if scope != AUTHORIZED_SOURCE_EVALUATION_SCOPE:
        return None, None, None
    if payload.get("not_for_clinical_validation") is not True:
        raise EvaluationDatasetError("Authorized-source datasets must explicitly forbid clinical validation use.")
    annotation_protocol_version = _require_string(payload, "annotation_protocol_version")
    source_snapshot = payload.get("source_snapshot")
    if not isinstance(source_snapshot, dict):
        raise EvaluationDatasetError("Authorized-source datasets require a source_snapshot object.")
    registry_schema_version = source_snapshot.get("registry_schema_version")
    registry_sha256 = source_snapshot.get("registry_sha256")
    source_identifiers = source_snapshot.get("source_identifiers")
    if not isinstance(registry_schema_version, str) or not registry_schema_version.strip():
        raise EvaluationDatasetError("source_snapshot.registry_schema_version must be a non-empty string.")
    if not isinstance(registry_sha256, str) or not SHA256_PATTERN.fullmatch(registry_sha256):
        raise EvaluationDatasetError("source_snapshot.registry_sha256 must be a lowercase SHA-256 value.")
    if not isinstance(source_identifiers, list) or not source_identifiers or not all(
        isinstance(identifier, str) and identifier.strip() for identifier in source_identifiers
    ):
        raise EvaluationDatasetError("source_snapshot.source_identifiers must be a non-empty list of strings.")
    if len(set(source_identifiers)) != len(source_identifiers):
        raise EvaluationDatasetError("source_snapshot.source_identifiers must be unique.")
    quality_gate = payload.get("quality_gate")
    if not isinstance(quality_gate, dict):
        raise EvaluationDatasetError("Authorized-source datasets require a quality_gate object.")
    minimum_case_count = quality_gate.get("minimum_case_count")
    required_categories = quality_gate.get("required_categories")
    if not isinstance(minimum_case_count, int) or minimum_case_count < 1:
        raise EvaluationDatasetError("quality_gate.minimum_case_count must be a positive integer.")
    if not isinstance(required_categories, list) or not required_categories or not all(
        isinstance(category, str) and category.strip() for category in required_categories
    ):
        raise EvaluationDatasetError("quality_gate.required_categories must be a non-empty list of strings.")
    return annotation_protocol_version, dict(source_snapshot), dict(quality_gate)


def load_dataset(path: Path) -> EvaluationDataset:
    """Load an immutable fixture manifest without inventing clinical labels."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise EvaluationDatasetError(f"Unable to read evaluation dataset: {path}") from error
    except json.JSONDecodeError as error:
        raise EvaluationDatasetError(f"Evaluation dataset is not valid JSON: {path}") from error
    if not isinstance(payload, dict):
        raise EvaluationDatasetError("Evaluation dataset root must be an object.")
    scope = _require_string(payload, "scope")
    annotation_protocol_version, source_snapshot, quality_gate = _governance_from_payload(payload, scope)
    cases_payload = payload.get("cases")
    if not isinstance(cases_payload, list) or not cases_payload:
        raise EvaluationDatasetError("Evaluation dataset must contain at least one case.")
    cases = tuple(_case_from_payload(case, scope == AUTHORIZED_SOURCE_EVALUATION_SCOPE) for case in cases_payload)
    questions = [case.question for case in cases]
    if len(set(questions)) != len(questions):
        raise EvaluationDatasetError("Evaluation dataset questions must be unique.")
    not_for_clinical_validation = payload.get("not_for_clinical_validation")
    if not isinstance(not_for_clinical_validation, bool):
        raise EvaluationDatasetError("not_for_clinical_validation must be a boolean.")
    if scope == DEMO_SCOPE and not_for_clinical_validation is not True:
        raise EvaluationDatasetError("Demo datasets must explicitly forbid clinical validation use.")
    if quality_gate is not None:
        if len(cases) < quality_gate["minimum_case_count"]:
            raise EvaluationDatasetError("Authorized-source dataset does not meet quality_gate.minimum_case_count.")
        categories = {case.category for case in cases}
        missing_categories = set(quality_gate["required_categories"]) - categories
        if missing_categories:
            raise EvaluationDatasetError(
                f"Authorized-source dataset is missing required categories: {sorted(missing_categories)}."
            )
    return EvaluationDataset(
        name=_require_string(payload, "name"),
        version=_require_string(payload, "version"),
        scope=scope,
        annotation_version=_require_string(payload, "annotation_version"),
        annotation_protocol_version=annotation_protocol_version,
        not_for_clinical_validation=not_for_clinical_validation,
        source_snapshot=source_snapshot,
        quality_gate=quality_gate,
        cases=cases,
    )


def load_fixture_dataset(name: str, version: str) -> EvaluationDataset:
    """Load a named, versioned repository fixture with a predictable path."""
    return load_dataset(DATASETS_ROOT / f"{name}-{version}.json")

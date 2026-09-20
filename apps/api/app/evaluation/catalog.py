"""Load and validate frozen evaluation dataset manifests."""

from dataclasses import dataclass
import json
from pathlib import Path

from app.db.models import AnswerStatus


DATASETS_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "evaluation"
DEMO_SCOPE = "demo-baseline"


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


@dataclass(frozen=True)
class EvaluationDataset:
    name: str
    version: str
    scope: str
    annotation_version: str
    not_for_clinical_validation: bool
    cases: tuple[EvaluationDatasetCase, ...]


def _require_string(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise EvaluationDatasetError(f"Dataset field '{field}' must be a non-empty string.")
    return value


def _case_from_payload(payload: object) -> EvaluationDatasetCase:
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
        and isinstance(selector.get("page"), int)
        and isinstance(selector.get("grade"), int)
        and 0 <= selector["grade"] <= 3
        for selector in evidence_selectors
    ):
        raise EvaluationDatasetError(
            "evidence_selectors must identify version, section, page, and a relevance grade from 0 through 3."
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

    return EvaluationDatasetCase(
        question=_require_string(payload, "question"),
        category=_require_string(payload, "category"),
        expected_status=expected_status,
        expected_answer=expected_answer,
        evidence_selectors=tuple(dict(selector) for selector in evidence_selectors),
        filters=dict(filters),
        notes=notes,
    )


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
    cases_payload = payload.get("cases")
    if not isinstance(cases_payload, list) or not cases_payload:
        raise EvaluationDatasetError("Evaluation dataset must contain at least one case.")
    cases = tuple(_case_from_payload(case) for case in cases_payload)
    questions = [case.question for case in cases]
    if len(set(questions)) != len(questions):
        raise EvaluationDatasetError("Evaluation dataset questions must be unique.")
    scope = _require_string(payload, "scope")
    not_for_clinical_validation = payload.get("not_for_clinical_validation")
    if not isinstance(not_for_clinical_validation, bool):
        raise EvaluationDatasetError("not_for_clinical_validation must be a boolean.")
    if scope == DEMO_SCOPE and not_for_clinical_validation is not True:
        raise EvaluationDatasetError("Demo datasets must explicitly forbid clinical validation use.")
    return EvaluationDataset(
        name=_require_string(payload, "name"),
        version=_require_string(payload, "version"),
        scope=scope,
        annotation_version=_require_string(payload, "annotation_version"),
        not_for_clinical_validation=not_for_clinical_validation,
        cases=cases,
    )


def load_fixture_dataset(name: str, version: str) -> EvaluationDataset:
    """Load a named, versioned repository fixture with a predictable path."""
    return load_dataset(DATASETS_ROOT / f"{name}-{version}.json")

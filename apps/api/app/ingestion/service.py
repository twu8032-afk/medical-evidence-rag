"""Transactional ingestion for traceable evidence records."""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.models import (
    Chunk,
    DocumentType,
    DocumentVersion,
    DocumentVersionStatus,
    IndexStatus,
    IndexVersion,
    IngestionJob,
    IngestionStatus,
    Section,
    SourceDocument,
)
from app.ingestion.markdown import DocumentMetadata, MarkdownIngestionError, parse_markdown_document
from app.ingestion.clinical_trials import ClinicalTrialIngestionError, parse_clinical_trial_document
from app.ingestion.openfda import (
    CHUNKER_VERSION as OPENFDA_CHUNKER_VERSION,
    PARSER_VERSION as OPENFDA_PARSER_VERSION,
    OpenFdaCanonicalizationError,
    canonical_content_sha256,
    chunk_openfda_label,
    parse_cleaned_openfda_record,
)
from app.registry.pilot import PilotRecord


PARSER_VERSION = "markdown-v1"
CHUNKING_CONFIG = {"strategy": "markdown-paragraph", "respect_structure": True}
EMBEDDING_CONFIG = {"provider": "none", "strategy": "keyword-baseline"}
CLINICAL_TRIAL_LICENSE_NOTICE = (
    "ClinicalTrials.gov structured registration record. This source is limited to approved internal verification use; "
    "it is not clinical validation and does not constitute treatment guidance."
)
OPENFDA_ORGANIZATION = "U.S. Food and Drug Administration (OpenFDA)"


class DocumentImportError(ValueError):
    def __init__(self, code: str, detail: str, ingestion_id: UUID | None = None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.ingestion_id = ingestion_id


@dataclass(frozen=True)
class DocumentImportCommand:
    source_file_uri: str
    source_bytes: bytes
    title: str
    organization: str
    document_type: DocumentType
    source_url: str
    license_notice: str
    version_label: str
    effective_date: date
    publication_date: date | None
    language: str


@dataclass(frozen=True)
class OpenFdaImportCommand:
    """One explicitly selected, previously cleaned OpenFDA NDJSON record."""

    source_file_uri: str
    source_sha256: str
    source_bytes: bytes
    license_notice: str
    token_limit: int = 700
    overlap_tokens: int = 100


@dataclass(frozen=True)
class ImportedDocument:
    ingestion_id: UUID
    status: IngestionStatus
    document_version_id: UUID | None
    document_version_status: DocumentVersionStatus | None
    index_version_id: UUID | None
    chunk_count: int | None
    error_code: str | None
    error_detail: str | None
    started_at: datetime | None
    finished_at: datetime | None


def _slug(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized[:40] or "version"


def _token_count(text: str) -> int:
    return len(re.findall(r"\w+|[^\s\w]", text))


def _citation_id(source_id: UUID, version_label: str, effective_date: date, locator: str, ordinal: int) -> str:
    return f"CIT-{source_id.hex[:12]}-{_slug(version_label)}-{effective_date:%Y%m%d}-{locator}-C{ordinal:03d}"


async def _mark_failed(
    session_factory: async_sessionmaker[AsyncSession], job_id: UUID, code: str, detail: str
) -> None:
    async with session_factory.begin() as session:
        job = await session.get(IngestionJob, job_id)
        if job is not None:
            job.status = IngestionStatus.FAILED
            job.error_code = code
            job.error_detail = detail
            job.finished_at = datetime.now(timezone.utc)


async def _get_or_create_source(session: AsyncSession, command: DocumentImportCommand) -> SourceDocument:
    statement = select(SourceDocument).where(
        SourceDocument.source_url == command.source_url,
        SourceDocument.organization == command.organization,
        SourceDocument.document_type == command.document_type,
    )
    source_document = (await session.execute(statement)).scalar_one_or_none()
    if source_document is None:
        return SourceDocument(
            title=command.title,
            organization=command.organization,
            document_type=command.document_type,
            source_url=command.source_url,
            license_notice=command.license_notice,
        )

    if source_document.title != command.title or source_document.license_notice != command.license_notice:
        raise DocumentImportError(
            "source_metadata_conflict",
            "The existing source document has different title or license metadata.",
        )
    return source_document


async def import_clinical_trial_document(
    engine: AsyncEngine,
    pilot_record: PilotRecord,
    source_bytes: bytes,
) -> ImportedDocument:
    """Import one checksum-pinned ClinicalTrials.gov pilot record transactionally."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    file_sha256 = sha256(source_bytes).hexdigest()
    if file_sha256 != pilot_record.sha256:
        raise DocumentImportError("source_checksum_mismatch", "The selected source file no longer matches its frozen pilot checksum.")
    try:
        parsed = parse_clinical_trial_document(source_bytes)
    except ClinicalTrialIngestionError as error:
        raise DocumentImportError("invalid_clinical_trial_json", str(error)) from error
    if parsed.nct_id != pilot_record.nct_id:
        raise DocumentImportError("source_identity_mismatch", "The selected source NCT ID does not match its frozen pilot record.")
    if parsed.last_updated != pilot_record.upstream_last_updated:
        raise DocumentImportError("source_version_mismatch", "The selected source update date does not match its frozen pilot record.")

    manifest = {
        "format": "clinicaltrials-json",
        "pilot_nct_id": pilot_record.nct_id,
        "registry_identifier": pilot_record.registry_identifier,
        "source_file_uri": pilot_record.local_path,
        "file_sha256": file_sha256,
        "parser_version": "clinicaltrials-json-v1",
        "not_for_clinical_validation": True,
    }
    async with session_factory.begin() as session:
        job = IngestionJob(
            status=IngestionStatus.RUNNING,
            input_manifest=manifest,
            started_at=datetime.now(timezone.utc),
        )
        session.add(job)
    job_id = job.id

    try:
        async with session_factory.begin() as session:
            command = DocumentImportCommand(
                source_file_uri=pilot_record.local_path,
                source_bytes=source_bytes,
                title=parsed.title,
                organization=parsed.organization,
                document_type=DocumentType.CLINICAL_TRIAL_REGISTRATION,
                source_url=pilot_record.source_url,
                license_notice=CLINICAL_TRIAL_LICENSE_NOTICE,
                version_label=parsed.last_updated,
                effective_date=date.fromisoformat(parsed.last_updated),
                publication_date=None,
                language="en",
            )
            source_document = await _get_or_create_source(session, command)
            session.add(source_document)
            await session.flush()
            existing = await session.scalar(
                select(DocumentVersion.id).where(
                    DocumentVersion.source_document_id == source_document.id,
                    DocumentVersion.file_sha256 == file_sha256,
                )
            )
            if existing is not None:
                raise DocumentImportError(
                    "duplicate_file",
                    "This exact ClinicalTrials.gov source file has already been imported for the study record.",
                )

            document_version = DocumentVersion(
                source_document_id=source_document.id,
                version_label=parsed.last_updated,
                effective_date=date.fromisoformat(parsed.last_updated),
                publication_date=None,
                language="en",
                file_sha256=file_sha256,
                source_file_uri=pilot_record.local_path,
                parser_version="clinicaltrials-json-v1",
                status=DocumentVersionStatus.PARSED,
            )
            session.add(document_version)
            await session.flush()

            sections: OrderedDict[tuple[str, ...], Section] = OrderedDict()
            for parsed_chunk in parsed.chunks:
                if parsed_chunk.section_path not in sections:
                    section = Section(
                        document_version_id=document_version.id,
                        ordinal=len(sections) + 1,
                        heading=parsed_chunk.section_path[-1],
                        section_path=list(parsed_chunk.section_path),
                        page_start=None,
                        page_end=None,
                        text="",
                    )
                    sections[parsed_chunk.section_path] = section
                    session.add(section)
            await session.flush()

            for ordinal, parsed_chunk in enumerate(parsed.chunks, start=1):
                section = sections[parsed_chunk.section_path]
                section.text = "\n\n".join(filter(None, (section.text, parsed_chunk.text)))
                session.add(
                    Chunk(
                        citation_id=_citation_id(
                            source_document.id,
                            parsed.last_updated,
                            date.fromisoformat(parsed.last_updated),
                            "F",
                            ordinal,
                        ),
                        document_version_id=document_version.id,
                        section_id=section.id,
                        ordinal=ordinal,
                        text=parsed_chunk.text,
                        token_count=_token_count(parsed_chunk.text),
                        page_start=None,
                        page_end=None,
                        source_locator=parsed_chunk.source_locator,
                    )
                )

            index_version = IndexVersion(
                label=f"keyword-{document_version.id.hex[:12]}",
                status=IndexStatus.PUBLISHED,
                chunking_config={"strategy": "clinicaltrials-structured-fields", "respect_structure": True},
                embedding_config=EMBEDDING_CONFIG,
                published_at=datetime.now(timezone.utc),
            )
            session.add(index_version)
            await session.flush()

            job = await session.get(IngestionJob, job_id)
            assert job is not None
            job.document_version_id = document_version.id
            job.index_version_id = index_version.id
            job.status = IngestionStatus.SUCCEEDED
            job.finished_at = datetime.now(timezone.utc)
            document_version.status = DocumentVersionStatus.PUBLISHED
            return ImportedDocument(
                ingestion_id=job_id,
                status=job.status,
                document_version_id=document_version.id,
                document_version_status=document_version.status,
                index_version_id=index_version.id,
                chunk_count=len(parsed.chunks),
                error_code=None,
                error_detail=None,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )
    except DocumentImportError as error:
        await _mark_failed(session_factory, job_id, error.code, error.detail)
        raise DocumentImportError(error.code, error.detail, job_id) from error
    except IntegrityError as error:
        detail = "The ClinicalTrials.gov document version conflicts with an existing immutable record."
        await _mark_failed(session_factory, job_id, "document_version_conflict", detail)
        raise DocumentImportError("document_version_conflict", detail, job_id) from error


async def import_openfda_label(engine: AsyncEngine, command: OpenFdaImportCommand) -> ImportedDocument:
    """Import exactly one selected cleaned OpenFDA record into the evidence chain."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", command.source_sha256):
        raise DocumentImportError("invalid_source_checksum", "OpenFDA source_sha256 must be a 64-character SHA-256 hex digest.")
    file_sha256 = sha256(command.source_bytes).hexdigest()
    try:
        payload = json.loads(command.source_bytes.decode("utf-8"))
        label = parse_cleaned_openfda_record(payload)
        parsed_chunks = chunk_openfda_label(label, command.token_limit, command.overlap_tokens)
    except UnicodeDecodeError as error:
        raise DocumentImportError("invalid_encoding", "OpenFDA cleaned record must be UTF-8 encoded.") from error
    except json.JSONDecodeError as error:
        raise DocumentImportError("invalid_openfda_json", "OpenFDA cleaned record must be valid JSON.") from error
    except (OpenFdaCanonicalizationError, ValueError) as error:
        raise DocumentImportError("invalid_openfda_record", str(error)) from error

    manifest = {
        "format": "openfda-cleaned-ndjson-record",
        "source_file_uri": command.source_file_uri,
        "source_sha256": command.source_sha256.lower(),
        "file_sha256": file_sha256,
        "label_id": label.label_id,
        "set_id": label.set_id,
        "version": label.version,
        "effective_date": label.effective_date.isoformat(),
        "canonical_content_sha256": canonical_content_sha256(label),
        "parser_version": OPENFDA_PARSER_VERSION,
        "chunker_version": OPENFDA_CHUNKER_VERSION,
        "token_limit": command.token_limit,
        "overlap_tokens": command.overlap_tokens,
    }
    async with session_factory.begin() as session:
        job = IngestionJob(status=IngestionStatus.RUNNING, input_manifest=manifest, started_at=datetime.now(timezone.utc))
        session.add(job)
    job_id = job.id

    try:
        async with session_factory.begin() as session:
            document_command = DocumentImportCommand(
                source_file_uri=command.source_file_uri,
                source_bytes=command.source_bytes,
                title=label.title,
                organization=OPENFDA_ORGANIZATION,
                document_type=DocumentType.DRUG_LABEL,
                source_url=label.source_url,
                license_notice=command.license_notice,
                version_label=f"{label.version}-{label.effective_date:%Y%m%d}",
                effective_date=label.effective_date,
                publication_date=None,
                language="en",
            )
            source_document = await _get_or_create_source(session, document_command)
            session.add(source_document)
            await session.flush()
            existing = await session.scalar(
                select(DocumentVersion.id).where(
                    DocumentVersion.source_document_id == source_document.id,
                    DocumentVersion.file_sha256 == file_sha256,
                )
            )
            if existing is not None:
                raise DocumentImportError("duplicate_file", "This exact selected OpenFDA label has already been imported.")
            document_version = DocumentVersion(
                source_document_id=source_document.id,
                version_label=document_command.version_label,
                effective_date=label.effective_date,
                publication_date=None,
                language="en",
                file_sha256=file_sha256,
                source_file_uri=command.source_file_uri,
                parser_version=OPENFDA_PARSER_VERSION,
                status=DocumentVersionStatus.PARSED,
            )
            session.add(document_version)
            await session.flush()

            sections: OrderedDict[tuple[str, ...], Section] = OrderedDict()
            for parsed_chunk in parsed_chunks:
                if parsed_chunk.section_path not in sections:
                    section = Section(
                        document_version_id=document_version.id,
                        ordinal=len(sections) + 1,
                        heading=parsed_chunk.section_path[-1],
                        section_path=list(parsed_chunk.section_path),
                        page_start=None,
                        page_end=None,
                        content_type=parsed_chunk.content_type,
                        text="",
                    )
                    sections[parsed_chunk.section_path] = section
                    session.add(section)
            await session.flush()
            for ordinal, parsed_chunk in enumerate(parsed_chunks, start=1):
                section = sections[parsed_chunk.section_path]
                section.text = "\n\n".join(filter(None, (section.text, parsed_chunk.text)))
                session.add(
                    Chunk(
                        citation_id=_citation_id(
                            source_document.id,
                            document_command.version_label,
                            label.effective_date,
                            "F",
                            ordinal,
                        ),
                        document_version_id=document_version.id,
                        section_id=section.id,
                        ordinal=ordinal,
                        text=parsed_chunk.text,
                        token_count=parsed_chunk.token_count,
                        page_start=None,
                        page_end=None,
                        source_locator={**parsed_chunk.source_locator, "label_id": label.label_id, "set_id": label.set_id},
                    )
                )
            index_version = IndexVersion(
                label=f"keyword-{document_version.id.hex[:12]}",
                status=IndexStatus.PUBLISHED,
                chunking_config={
                    "strategy": OPENFDA_CHUNKER_VERSION,
                    "respect_structure": True,
                    "token_limit": command.token_limit,
                    "overlap_tokens": command.overlap_tokens,
                },
                embedding_config=EMBEDDING_CONFIG,
                document_count=1,
                chunk_count=len(parsed_chunks),
                published_at=datetime.now(timezone.utc),
            )
            session.add(index_version)
            await session.flush()
            job = await session.get(IngestionJob, job_id)
            assert job is not None
            job.document_version_id = document_version.id
            job.index_version_id = index_version.id
            job.status = IngestionStatus.SUCCEEDED
            job.finished_at = datetime.now(timezone.utc)
            document_version.status = DocumentVersionStatus.PUBLISHED
            return ImportedDocument(
                ingestion_id=job_id,
                status=job.status,
                document_version_id=document_version.id,
                document_version_status=document_version.status,
                index_version_id=index_version.id,
                chunk_count=len(parsed_chunks),
                error_code=None,
                error_detail=None,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )
    except DocumentImportError as error:
        await _mark_failed(session_factory, job_id, error.code, error.detail)
        raise DocumentImportError(error.code, error.detail, job_id) from error
    except IntegrityError as error:
        detail = "The OpenFDA label conflicts with an existing immutable document version."
        await _mark_failed(session_factory, job_id, "document_version_conflict", detail)
        raise DocumentImportError("document_version_conflict", detail, job_id) from error


async def import_markdown_document(engine: AsyncEngine, command: DocumentImportCommand) -> ImportedDocument:
    """Persist one complete document version or leave only a failed job audit record."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    file_sha256 = sha256(command.source_bytes).hexdigest()
    manifest = {
        "format": "markdown",
        "source_file_uri": command.source_file_uri,
        "file_sha256": file_sha256,
        "parser_version": PARSER_VERSION,
    }

    async with session_factory.begin() as session:
        job = IngestionJob(
            status=IngestionStatus.RUNNING,
            input_manifest=manifest,
            started_at=datetime.now(timezone.utc),
        )
        session.add(job)
    job_id = job.id

    try:
        markdown = command.source_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        detail = "Markdown source must be UTF-8 encoded."
        await _mark_failed(session_factory, job_id, "invalid_encoding", detail)
        raise DocumentImportError("invalid_encoding", detail, job_id) from error

    try:
        async with session_factory.begin() as session:
            source_document = await _get_or_create_source(session, command)
            session.add(source_document)
            await session.flush()

            existing = await session.scalar(
                select(DocumentVersion.id).where(
                    DocumentVersion.source_document_id == source_document.id,
                    DocumentVersion.file_sha256 == file_sha256,
                )
            )
            if existing is not None:
                raise DocumentImportError(
                    "duplicate_file",
                    "This exact source file has already been imported for the source document.",
                )

            metadata = DocumentMetadata(
                document_id=str(source_document.id),
                title=command.title,
                version=command.version_label,
                effective_date=command.effective_date,
                source_url=command.source_url,
            )
            parsed_chunks = parse_markdown_document(markdown, metadata)
            if not parsed_chunks:
                raise DocumentImportError("empty_document", "Markdown source contains no retrievable evidence text.")

            document_version = DocumentVersion(
                source_document_id=source_document.id,
                version_label=command.version_label,
                effective_date=command.effective_date,
                publication_date=command.publication_date,
                language=command.language,
                file_sha256=file_sha256,
                source_file_uri=command.source_file_uri,
                parser_version=PARSER_VERSION,
                status=DocumentVersionStatus.PARSED,
            )
            session.add(document_version)
            await session.flush()

            sections: OrderedDict[tuple[str, ...], Section] = OrderedDict()
            for parsed_chunk in parsed_chunks:
                if parsed_chunk.section_path not in sections:
                    section = Section(
                        document_version_id=document_version.id,
                        ordinal=len(sections) + 1,
                        heading=parsed_chunk.section_path[-1],
                        section_path=list(parsed_chunk.section_path),
                        page_start=parsed_chunk.page_number,
                        page_end=parsed_chunk.page_number,
                        text="",
                    )
                    sections[parsed_chunk.section_path] = section
                    session.add(section)
            await session.flush()

            for ordinal, parsed_chunk in enumerate(parsed_chunks, start=1):
                section = sections[parsed_chunk.section_path]
                section.text = "\n\n".join(filter(None, (section.text, parsed_chunk.text)))
                section.page_start = min(section.page_start or parsed_chunk.page_number, parsed_chunk.page_number)
                section.page_end = max(section.page_end or parsed_chunk.page_number, parsed_chunk.page_number)
                session.add(
                    Chunk(
                        citation_id=_citation_id(
                            source_document.id,
                            command.version_label,
                            command.effective_date,
                            f"P{parsed_chunk.page_number}",
                            ordinal,
                        ),
                        document_version_id=document_version.id,
                        section_id=section.id,
                        ordinal=ordinal,
                        text=parsed_chunk.text,
                        token_count=_token_count(parsed_chunk.text),
                        page_start=parsed_chunk.page_number,
                        page_end=parsed_chunk.page_number,
                        source_locator={"page": parsed_chunk.page_number, "section_path": list(parsed_chunk.section_path)},
                    )
                )

            index_version = IndexVersion(
                label=f"keyword-{document_version.id.hex[:12]}",
                status=IndexStatus.PUBLISHED,
                chunking_config=CHUNKING_CONFIG,
                embedding_config=EMBEDDING_CONFIG,
                published_at=datetime.now(timezone.utc),
            )
            session.add(index_version)
            await session.flush()

            job = await session.get(IngestionJob, job_id)
            assert job is not None
            job.document_version_id = document_version.id
            job.index_version_id = index_version.id
            job.status = IngestionStatus.SUCCEEDED
            job.finished_at = datetime.now(timezone.utc)
            document_version.status = DocumentVersionStatus.PUBLISHED

            return ImportedDocument(
                ingestion_id=job_id,
                status=job.status,
                document_version_id=document_version.id,
                document_version_status=document_version.status,
                index_version_id=index_version.id,
                chunk_count=len(parsed_chunks),
                error_code=None,
                error_detail=None,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )
    except MarkdownIngestionError as error:
        await _mark_failed(session_factory, job_id, "invalid_markdown", str(error))
        raise DocumentImportError("invalid_markdown", str(error), job_id) from error
    except DocumentImportError as error:
        await _mark_failed(session_factory, job_id, error.code, error.detail)
        raise DocumentImportError(error.code, error.detail, job_id) from error
    except IntegrityError as error:
        detail = "The document version conflicts with an existing immutable record."
        await _mark_failed(session_factory, job_id, "document_version_conflict", detail)
        raise DocumentImportError("document_version_conflict", detail, job_id) from error

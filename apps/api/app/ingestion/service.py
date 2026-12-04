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
    """导入一条 ClinicalTrials.gov pilot 记录（带 checksum 锁定，全事务式）。

    流程分四个阶段：
      1. 预校验：checksum 匹配 → parser 解析 → NCT 身份匹配 → 版本日期匹配（三重锁定）
      2. 创建 IngestionJob（RUNNING 状态，第一事务单独提交，保证失败也有审计记录）
      3. 业务入库（第二事务）：SourceDocument → DocumentVersion → Section → Chunk → IndexVersion
      4. 标记 Job 为 SUCCEEDED（或异常时 _mark_failed 标记 FAILED）
    """
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # ── 阶段 1：三重预校验（任何一项不匹配直接拒绝，不写入任何数据）──────────────
    file_sha256 = sha256(source_bytes).hexdigest()
    # 校验 1：文件 checksum 必须与 pilot 清单中冻结的 sha256 完全一致
    if file_sha256 != pilot_record.sha256:
        raise DocumentImportError("source_checksum_mismatch", "The selected source file no longer matches its frozen pilot checksum.")
    try:
        # 调用 clinical_trials.py 的 parser，将原始 JSON 转换为结构化 chunks
        parsed = parse_clinical_trial_document(source_bytes)
    except ClinicalTrialIngestionError as error:
        raise DocumentImportError("invalid_clinical_trial_json", str(error)) from error
    # 校验 2：解析出的 NCT ID 必须与 pilot 清单中的 nct_id 一致
    if parsed.nct_id != pilot_record.nct_id:
        raise DocumentImportError("source_identity_mismatch", "The selected source NCT ID does not match its frozen pilot record.")
    # 校验 3：解析出的上游更新日期必须与 pilot 清单中的 upstream_last_updated 一致
    if parsed.last_updated != pilot_record.upstream_last_updated:
        raise DocumentImportError("source_version_mismatch", "The selected source update date does not match its frozen pilot record.")

    # ── 阶段 2：创建 IngestionJob（第一事务）─────────────────────────────────────
    # manifest 是本次摄入的完整输入快照，落库后可用于事后复盘
    manifest = {
        "format": "clinicaltrials-json",
        "pilot_nct_id": pilot_record.nct_id,
        "registry_identifier": pilot_record.registry_identifier,
        "source_file_uri": pilot_record.local_path,
        "file_sha256": file_sha256,
        "parser_version": "clinicaltrials-json-v1",
        "not_for_clinical_validation": True,
    }
    # 单独开一个事务先写 RUNNING 状态的 Job，保证即使后续业务事务崩溃也有记录
    async with session_factory.begin() as session:
        job = IngestionJob(
            status=IngestionStatus.RUNNING,
            input_manifest=manifest,
            started_at=datetime.now(timezone.utc),
        )
        session.add(job)
    job_id = job.id

    try:
        # ── 阶段 3：业务入库（第二事务，原子写入 6 张表）───────────────────────────
        async with session_factory.begin() as session:
            # 3a. 组装 DocumentImportCommand（供 _get_or_create_source 使用）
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

            # 3b. 获取或创建 SourceDocument（按 source_url + organization + document_type 唯一键复用）
            source_document = await _get_or_create_source(session, command)
            session.add(source_document)
            await session.flush()

            # 3c. 查重：同一个 source_document 下，相同 sha256 的 DocumentVersion 已存在则拒绝
            # 这保证了 append-only 版本模型不被破坏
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

            # 3d. 写入 DocumentVersion（版本不可变实体，记录 parser_version 供追溯）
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

            # 3e. 第一遍遍历：按 section_path 聚合，每个唯一 section_path 创建一个 Section
            # OrderedDict 保证 section 的 ordinal 顺序与解析出的顺序一致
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

            # 3f. 第二遍遍历：写 Chunk（检索的最小单元），同时将 chunk.text 合并到 section.text
            # citation_id 格式：CIT-{source_id前12位}-{版本slug}-{生效日期}-F-{序号}
            # F 表示这是 ClinicalTrials.gov 来源的定位符（Free-form field 占位）
            for ordinal, parsed_chunk in enumerate(parsed.chunks, start=1):
                section = sections[parsed_chunk.section_path]
                # 同一 section 下多个 chunk 的 text 用空行合并到 section.text，形成概览视图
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

            # 3g. 发布 IndexVersion（chunking/embedding 配置快照，当前 embedding 为 none，仅 keyword）
            index_version = IndexVersion(
                label=f"keyword-{document_version.id.hex[:12]}",
                status=IndexStatus.PUBLISHED,
                chunking_config={"strategy": "clinicaltrials-structured-fields", "respect_structure": True},
                embedding_config=EMBEDDING_CONFIG,
                published_at=datetime.now(timezone.utc),
            )
            session.add(index_version)
            await session.flush()

            # ── 阶段 4：标记完成 ───────────────────────────────────────────────────
            job = await session.get(IngestionJob, job_id)
            assert job is not None
            # 回填关联 ID，更新状态为 SUCCEEDED，并记录完成时间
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
        # 业务逻辑错误：把之前 RUNNING 的 Job 标记为 FAILED，保留审计记录
        await _mark_failed(session_factory, job_id, error.code, error.detail)
        raise DocumentImportError(error.code, error.detail, job_id) from error
    except IntegrityError as error:
        # 数据库约束冲突（如唯一键违反）：说明与不可变的历史记录冲突
        detail = "The ClinicalTrials.gov document version conflicts with an existing immutable record."
        await _mark_failed(session_factory, job_id, "document_version_conflict", detail)
        raise DocumentImportError("document_version_conflict", detail, job_id) from error


async def import_openfda_label(engine: AsyncEngine, command: OpenFdaImportCommand) -> ImportedDocument:
    """导入一条 OpenFDA 清洗后的药品标签记录。

    与 ClinicalTrials 管线的差异：
      - 没有 pilot 清单锁定（OpenFDA 允许自由导入，不做 checksum 冻结）
      - 调用方需提供 source_sha256（可选校验）+ token_limit / overlap_tokens（切块参数）
      - Section 多了 content_type 字段（区分 text / table，因为 OpenFDA 标签里有大量表格）
      - Chunk.source_locator 额外附加 label_id + set_id（供 FDA 原始文档定位）
      - IndexVersion 的 chunking_config 记录 token_limit 和 overlap_tokens（ClinicalTrials 不记录这些）
    """
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # ── 阶段 1：输入校验 + 解析 + 切块（全部在事务外，不产生任何 DB 写入）────────
    # 校验调用方传入的 source_sha256 格式（如果传入的话；OpenFDA 不像 ClinicalTrials 强制校验）
    if not re.fullmatch(r"[0-9a-fA-F]{64}", command.source_sha256):
        raise DocumentImportError("invalid_source_checksum", "OpenFDA source_sha256 must be a 64-character SHA-256 hex digest.")
    file_sha256 = sha256(command.source_bytes).hexdigest()
    try:
        # 三步解析：bytes → JSON payload → CanonicalLabel（规范化 21 种 SPL 章节）→ chunks（token-limit 切块）
        payload = json.loads(command.source_bytes.decode("utf-8"))
        label = parse_cleaned_openfda_record(payload)
        parsed_chunks = chunk_openfda_label(label, command.token_limit, command.overlap_tokens)
    except UnicodeDecodeError as error:
        raise DocumentImportError("invalid_encoding", "OpenFDA cleaned record must be UTF-8 encoded.") from error
    except json.JSONDecodeError as error:
        raise DocumentImportError("invalid_openfda_json", "OpenFDA cleaned record must be valid JSON.") from error
    except (OpenFdaCanonicalizationError, ValueError) as error:
        raise DocumentImportError("invalid_openfda_record", str(error)) from error

    # ── 阶段 2：创建 IngestionJob（第一事务，单独 commit 保证失败也留审计记录）──
    # OpenFDA 的 manifest 比 ClinicalTrials 更丰富：
    #   - canonical_content_sha256：规范化后文本的 hash（和原始文件 hash 不同）
    #   - parser_version + chunker_version：解析和切块是两段独立版本
    #   - token_limit + overlap_tokens：切块参数快照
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
        # ── 阶段 3：业务入库（第二事务，原子写入 6 张表）───────────────────────────
        async with session_factory.begin() as session:
            # 3a. 组装 DocumentImportCommand（供 _get_or_create_source 使用）
            # OpenFDA 的 organization 硬编码为 "U.S. Food and Drug Administration (OpenFDA)"
            # 不允许调用方传入，防止同一个 FDA 来源被拆成多个 SourceDocument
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

            # 3b. 获取或创建 SourceDocument（按 source_url + organization + document_type 唯一键复用）
            source_document = await _get_or_create_source(session, document_command)
            session.add(source_document)
            await session.flush()

            # 3c. 查重：同一个 source_document 下，相同 sha256 的 DocumentVersion 已存在则拒绝
            existing = await session.scalar(
                select(DocumentVersion.id).where(
                    DocumentVersion.source_document_id == source_document.id,
                    DocumentVersion.file_sha256 == file_sha256,
                )
            )
            if existing is not None:
                raise DocumentImportError("duplicate_file", "This exact selected OpenFDA label has already been imported.")

            # 3d. 写入 DocumentVersion（版本不可变实体）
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

            # 3e. 第一遍遍历：按 section_path 聚合，每个唯一 section_path 创建一个 Section
            # OpenFDA 的 Section 多了 content_type 字段（text / table），因为标签里有大量 FDA 结构表格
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

            # 3f. 第二遍遍历：写 Chunk（检索最小单元）+ 合并 section.text
            # OpenFDA 的 Chunk.source_locator 额外附加 label_id + set_id
            # 这两个字段来自 FDA 的原始文档 ID 体系，方便后续追溯到 FDA 官方查询页面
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

            # 3g. 发布 IndexVersion
            # OpenFDA 的 chunking_config 额外记录 token_limit + overlap_tokens（ClinicalTrials 不存这些，因为结构化字段不需要）
            # document_count + chunk_count 是 OpenFDA 管线特有的统计字段，ClinicalTrials 不填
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

            # ── 阶段 4：标记完成 ───────────────────────────────────────────────────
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
        # 业务逻辑错误：把之前 RUNNING 的 Job 标记为 FAILED，保留审计记录
        await _mark_failed(session_factory, job_id, error.code, error.detail)
        raise DocumentImportError(error.code, error.detail, job_id) from error
    except IntegrityError as error:
        # 数据库约束冲突：说明与不可变的历史记录冲突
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
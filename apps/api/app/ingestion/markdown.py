"""Parse structured Markdown into source-traceable evidence chunks.

The first ingestion format uses explicit HTML page markers, for example
``<!-- page: 8 -->``. A later PDF parser can produce the same intermediate
format, allowing retrieval code to remain independent of the original file.
"""

from dataclasses import dataclass
from datetime import date
import re


PAGE_MARKER = re.compile(r"^<!--\s*page:\s*(\d+)\s*-->$")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass(frozen=True)
class DocumentMetadata:
    """Stable source information shared by every chunk from one document version."""

    document_id: str
    title: str
    version: str
    effective_date: date
    source_url: str


@dataclass(frozen=True)
class EvidenceChunk:
    """A retrieval unit whose text can be traced to a document location."""

    chunk_id: str
    text: str
    document_id: str
    document_title: str
    document_version: str
    effective_date: date
    source_url: str
    page_number: int
    section_path: tuple[str, ...]


class MarkdownIngestionError(ValueError):
    """Raised when Markdown cannot support a traceable evidence chunk."""


def parse_markdown_document(markdown: str, metadata: DocumentMetadata) -> list[EvidenceChunk]:
    """Create one chunk per non-empty paragraph under a numbered document section.

    The parser treats first-level headings as the document title and starts the
    retrievable section hierarchy at level two. This prevents a document title
    from being repeated in every section path while retaining nested sections.
    """

    current_page: int | None = None
    headings: dict[int, str] = {}
    paragraph_lines: list[str] = []
    chunks: list[EvidenceChunk] = []

    def flush_paragraph() -> None:
        nonlocal paragraph_lines
        if not paragraph_lines:
            return
        if current_page is None:
            raise MarkdownIngestionError("Evidence text must follow a page marker.")

        section_path = tuple(headings[level] for level in sorted(headings) if level >= 2)
        if not section_path:
            raise MarkdownIngestionError("Evidence text must appear under a level-two or deeper heading.")

        text = " ".join(line.strip() for line in paragraph_lines).strip()
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{metadata.document_id}-p{current_page}-c{len(chunks) + 1:03d}",
                text=text,
                document_id=metadata.document_id,
                document_title=metadata.title,
                document_version=metadata.version,
                effective_date=metadata.effective_date,
                source_url=metadata.source_url,
                page_number=current_page,
                section_path=section_path,
            )
        )
        paragraph_lines = []

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        page_match = PAGE_MARKER.match(line)
        heading_match = HEADING.match(line)

        if page_match:
            flush_paragraph()
            current_page = int(page_match.group(1))
            continue

        if heading_match:
            flush_paragraph()
            level = len(heading_match.group(1))
            headings[level] = heading_match.group(2)
            for deeper_level in tuple(headings):
                if deeper_level > level:
                    del headings[deeper_level]
            continue

        if not line:
            flush_paragraph()
            continue

        paragraph_lines.append(line)

    flush_paragraph()
    return chunks

from datetime import date

import pytest

from app.ingestion.markdown import DocumentMetadata, MarkdownIngestionError, parse_markdown_document


METADATA = DocumentMetadata(
    document_id="fictional-amoxicillin-2026",
    title="示例药品说明书",
    version="2026 年修订版",
    effective_date=date(2026, 4, 1),
    source_url="https://example.test/amoxicillin-2026.pdf",
)


def test_parse_markdown_document_preserves_page_section_and_source_metadata():
    markdown = """# 示例药品说明书
<!-- page: 6 -->
## 禁忌
对本品及其成分过敏者禁用。

### 肝功能
严重肝功能不全者禁用。

<!-- page: 7 -->
## 不良反应
常见不良反应包括恶心、腹泻和皮疹。
"""

    chunks = parse_markdown_document(markdown, METADATA)

    assert [(chunk.page_number, chunk.section_path, chunk.text) for chunk in chunks] == [
        (6, ("禁忌",), "对本品及其成分过敏者禁用。"),
        (6, ("禁忌", "肝功能"), "严重肝功能不全者禁用。"),
        (7, ("不良反应",), "常见不良反应包括恶心、腹泻和皮疹。"),
    ]
    assert chunks[0].chunk_id == "fictional-amoxicillin-2026-p6-c001"
    assert chunks[0].document_title == "示例药品说明书"
    assert chunks[0].document_version == "2026 年修订版"
    assert chunks[0].effective_date == date(2026, 4, 1)
    assert chunks[0].source_url == "https://example.test/amoxicillin-2026.pdf"


def test_parse_markdown_document_rejects_text_without_traceable_section():
    markdown = """<!-- page: 1 -->
这是没有章节归属的文字。
"""

    with pytest.raises(MarkdownIngestionError, match="level-two"):
        parse_markdown_document(markdown, METADATA)


def test_parse_markdown_document_rejects_text_without_page_number():
    markdown = """## 禁忌
对本品及其成分过敏者禁用。
"""

    with pytest.raises(MarkdownIngestionError, match="page marker"):
        parse_markdown_document(markdown, METADATA)

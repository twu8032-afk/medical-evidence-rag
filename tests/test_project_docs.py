from pathlib import Path


DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_project_documents_have_required_sections():
    required_sections = {
        "PRD.md": ["# 产品设计", "## 3. 产品边界与安全原则", "## 5. MVP 范围", "## 7. MVP 验收标准"],
        "Technical_Design.md": ["# 技术方案", "## 3. 总体架构与数据流", "## 5. RAG 策略", "## 6. API 草案"],
        "Delivery_Plan.md": ["# 交付与质量计划", "## 2. 实施阶段", "## 3. 评测与质量门禁"],
    }

    for filename, sections in required_sections.items():
        content = (DOCS / filename).read_text(encoding="utf-8")
        for section in sections:
            assert section in content

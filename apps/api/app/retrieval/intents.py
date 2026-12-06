"""Shared drug-label section intent detection for evidence retrieval and answers."""

from dataclasses import dataclass
import re


_NORMALIZE_INTENT_TEXT = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


@dataclass(frozen=True)
class SectionIntent:
    """A user-facing label topic and the corresponding canonical section names."""

    name: str
    query_aliases: tuple[str, ...]
    section_aliases: tuple[str, ...]


SECTION_INTENTS = (
    SectionIntent(
        name="boxed_warning",
        query_aliases=("boxed warning", "black box warning", "warning", "黑框警告"),
        section_aliases=("boxed warning", "black box warning", "黑框警告"),
    ),
    SectionIntent(
        name="dosage_and_administration",
        query_aliases=(
            "dosage and administration",
            "dosage",
            "administration",
            "用法用量",
            "用法",
            "用量",
            "剂量",
            "给药方式",
        ),
        section_aliases=("dosage and administration", "用法用量"),
    ),
    SectionIntent(
        name="contraindications",
        query_aliases=("contraindications", "禁忌症", "禁忌", "禁用"),
        section_aliases=("contraindications", "禁忌症", "禁忌"),
    ),
    SectionIntent(
        name="adverse_reactions",
        query_aliases=("adverse reactions", "不良反应", "副作用"),
        section_aliases=("adverse reactions", "不良反应"),
    ),
    SectionIntent(
        name="drug_interactions",
        query_aliases=("drug interactions", "药物相互作用", "相互作用"),
        section_aliases=("drug interactions", "药物相互作用", "相互作用"),
    ),
    SectionIntent(
        name="warnings_and_precautions",
        query_aliases=(
            "warnings and precautions",
            "precautions",
            "警告与注意事项",
            "注意事项",
            "需要注意什么",
            "注意什么",
            "需要注意",
            "注意",
            "警告",
        ),
        section_aliases=(
            "warnings and precautions",
            "warnings and cautions",
            "precautions",
            "警告与注意事项",
            "注意事项",
        ),
    ),
    SectionIntent(
        name="indications_and_usage",
        query_aliases=(
            "indications and usage",
            "indications",
            "适应症与用途",
            "适应症",
            "适应证",
            "适用症",
            "用途",
            "治什么",
            "用于什么",
        ),
        section_aliases=("indications and usage", "适应症与用途", "适应症", "适应证"),
    ),
    SectionIntent(
        name="pregnancy",
        query_aliases=("pregnancy", "妊娠", "孕期", "怀孕", "孕妇用药"),
        section_aliases=("pregnancy", "妊娠", "孕妇用药"),
    ),
    SectionIntent(
        name="nursing",
        query_aliases=("nursing", "breastfeeding", "哺乳", "母乳", "哺乳期"),
        section_aliases=("nursing mothers", "nursing", "breastfeeding", "哺乳", "母乳"),
    ),
    SectionIntent(
        name="pediatric_use",
        query_aliases=("pediatric use", "pediatric", "儿童用药", "儿科用药", "儿童", "儿科", "小孩"),
        section_aliases=("pediatric use", "pediatric", "儿童用药", "儿科用药"),
    ),
    SectionIntent(
        name="geriatric_use",
        query_aliases=("geriatric use", "geriatric", "老年人用药", "老年用药", "老年人", "老人", "老年"),
        section_aliases=("geriatric use", "geriatric", "老年人用药", "老年用药"),
    ),
    SectionIntent(
        name="clinical_pharmacology",
        query_aliases=("clinical pharmacology", "pharmacology", "临床药理", "药理作用", "药理"),
        section_aliases=("clinical pharmacology", "临床药理", "药理作用"),
    ),
    SectionIntent(
        name="overdosage",
        query_aliases=("overdosage", "overdose", "过量用药", "药物过量", "过量"),
        section_aliases=("overdosage", "overdose", "过量用药", "药物过量"),
    ),
    SectionIntent(
        name="storage_and_handling",
        query_aliases=("storage and handling", "storage", "储存与处理", "储存", "贮藏", "保存"),
        section_aliases=("storage and handling", "储存与处理", "储存", "贮藏", "保存"),
    ),
    SectionIntent(
        name="how_supplied",
        query_aliases=("how supplied", "供应规格", "包装规格", "包装", "供应"),
        section_aliases=("how supplied", "供应规格", "包装规格", "包装"),
    ),
    SectionIntent(
        name="patient_counseling_information",
        query_aliases=(
            "patient counseling information",
            "patient counseling",
            "患者用药指导",
            "患者咨询",
            "用药指导",
        ),
        section_aliases=(
            "patient counseling information",
            "patient counseling",
            "患者用药指导",
            "患者咨询",
            "用药指导",
        ),
    ),
)


def normalize_intent_text(value: str) -> str:
    """Normalize user text and section labels solely for intent matching."""
    return _NORMALIZE_INTENT_TEXT.sub("", value.casefold())


def detect_section_intents(query: str) -> tuple[SectionIntent, ...]:
    """Return every known label-section intent explicitly named by the query."""
    normalized_query = normalize_intent_text(query)
    intents = tuple(
        intent
        for intent in SECTION_INTENTS
        if any(normalize_intent_text(alias) in normalized_query for alias in intent.query_aliases)
    )
    explicit_boxed_warning = any(
        normalize_intent_text(alias) in normalized_query
        for alias in ("boxed warning", "black box warning", "黑框警告")
    )
    if not explicit_boxed_warning:
        return intents
    return tuple(intent for intent in intents if intent.name != "warnings_and_precautions")


def intent_matches_section(intent: SectionIntent, section_path: tuple[str, ...] | list[str]) -> bool:
    """Whether a canonical label section path satisfies an explicit intent."""
    normalized_section = normalize_intent_text(" ".join(section_path))
    return any(
        normalize_intent_text(alias) in normalized_section for alias in intent.section_aliases
    )

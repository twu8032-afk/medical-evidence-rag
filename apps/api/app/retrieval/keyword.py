"""A small, explainable keyword retriever for traceable evidence chunks."""

from dataclasses import dataclass
import re
from typing import Iterable

from app.ingestion.markdown import EvidenceChunk
from app.retrieval.intents import detect_section_intents, intent_matches_section, normalize_intent_text


CHINESE_TEXT = re.compile(r"[\u4e00-\u9fff]+")
LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,}")
MIN_TERM_LENGTH = 2
MAX_TERM_LENGTH = 8
STRUCTURED_FIELD_ALIASES = {
    "疾病或状况": ("conditions",),
    "干预措施": ("interventions",),
    "纳入和排除标准": ("eligibility",),
    "研究设计": ("study design",),
    "主要结局": ("primary outcomes",),
    "研究标题": ("study record",),
    "总体状态": ("study record",),
}
_CHINESE_ENTITY_FILLERS = (
    "使用时",
    "服用时",
    "这个药",
    "该药",
    "药品",
    "标签",
    "说明书",
    "请问",
    "什么",
    "怎么",
    "如何",
    "哪些",
    "有何",
    "是否",
    "可以",
    "能否",
    "对于",
    "关于",
    "这个",
    "该",
    "的",
    "有",
    "对",
)


@dataclass(frozen=True)
class RetrievalResult:
    """A retrieved chunk and the observable reasons it was selected."""

    chunk: EvidenceChunk
    score: int
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class QueryTerm:
    value: str
    text_score: int = 3
    section_score: int = 2


class KeywordRetriever:
    """Rank chunks using only terms that occur in the user's question.

    This deliberately small first version keeps every ranking reason visible:
    a match in evidence text is stronger than a section-title match, which is
    stronger than a document-title match. It is a baseline, not a substitute
    for a Chinese tokenizer or semantic retrieval.
    """

    def search(self, question: str, chunks: Iterable[EvidenceChunk]) -> list[RetrievalResult]:
        chunk_list = list(chunks)
        chunk_list = self._scope_to_explicit_document(question, chunk_list)
        chunk_list = self._scope_to_explicit_label_sections(question, chunk_list)
        if not chunk_list:
            return []
        query_terms = self._query_terms(question, chunk_list)
        structured_sections = self._structured_sections(question, chunk_list)
        results: list[RetrievalResult] = []

        for chunk in chunk_list:
            score, matched_terms = self._score(chunk, query_terms)
            if score:
                results.append(
                    RetrievalResult(
                        chunk=chunk,
                        score=score,
                        matched_terms=tuple(matched_terms),
                    )
                )

        ranked_results = sorted(results, key=lambda result: (-result.score, result.chunk.chunk_id))
        if not structured_sections:
            return ranked_results

        structured_results = [
            result
            for result in ranked_results
            if any(
                section_alias in " ".join(result.chunk.section_path).casefold()
                for section_alias in structured_sections
            )
        ]
        # Prefer explicitly requested registry fields over the NCT-bearing
        # record summary, but only when those structured sections exist.
        return structured_results or ranked_results

    @staticmethod
    def _scope_to_explicit_label_sections(
        question: str,
        chunks: list[EvidenceChunk],
    ) -> list[EvidenceChunk]:
        """Enforce explicit drug-label sections before score-based ranking.

        Label intents have clinical meaning. Once one is detected, unrelated
        sections must not become a fallback merely because their text happens
        to share more query terms.
        """
        intents = detect_section_intents(question)
        if not intents:
            return chunks
        return [
            chunk
            for chunk in chunks
            if any(intent_matches_section(intent, chunk.section_path) for intent in intents)
        ]

    @staticmethod
    def _scope_to_explicit_document(question: str, chunks: list[EvidenceChunk]) -> list[EvidenceChunk]:
        """Restrict a named medicine query before scoring its label sections."""
        question_terms = set(LATIN_TERM.findall(question.casefold()))
        matched_titles = {
            chunk.document_title
            for chunk in chunks
            if any(
                token in question_terms
                for token in LATIN_TERM.findall(chunk.document_title.casefold())
                if len(token) >= 4 and token not in {"drug", "label", "openfda"}
            )
        }
        return [chunk for chunk in chunks if chunk.document_title in matched_titles] if matched_titles else chunks

    @staticmethod
    def _structured_sections(question: str, chunks: list[EvidenceChunk]) -> frozenset[str]:
        searchable_sections = " ".join(" ".join(chunk.section_path) for chunk in chunks).casefold()
        sections = {
            alias.casefold()
            for phrase, aliases in STRUCTURED_FIELD_ALIASES.items()
            if phrase.casefold() in question.casefold()
            for alias in aliases
            if alias.casefold() in searchable_sections
        }
        sections.update(
            alias.casefold()
            for intent in detect_section_intents(question)
            for alias in intent.section_aliases
            if any(intent_matches_section(intent, chunk.section_path) for chunk in chunks)
        )
        return frozenset(sections)

    @staticmethod
    def _query_terms(question: str, chunks: list[EvidenceChunk]) -> tuple[QueryTerm, ...]:
        searchable_text = " ".join(
            " ".join((chunk.document_title, *chunk.section_path, chunk.text)) for chunk in chunks
        ).casefold()
        terms: set[str] = set()

        for chinese_sequence in CHINESE_TEXT.findall(question):
            max_length = min(MAX_TERM_LENGTH, len(chinese_sequence))
            for length in range(MIN_TERM_LENGTH, max_length + 1):
                for start in range(len(chinese_sequence) - length + 1):
                    candidate = chinese_sequence[start : start + length]
                    if candidate in searchable_text:
                        terms.add(candidate)

        for candidate in LATIN_TERM.findall(question):
            normalized_candidate = candidate.casefold()
            if (
                normalized_candidate in searchable_text
                and not KeywordRetriever._is_document_title_term(normalized_candidate, chunks)
            ):
                terms.add(normalized_candidate)

        meaningful_terms = {
            term
            for term in terms
            if not any(term != other and term in other for other in terms)
        }
        field_aliases = KeywordRetriever._structured_sections(question, chunks)
        label_aliases = KeywordRetriever._label_section_aliases(question, chunks)
        if (
            KeywordRetriever._has_chinese_label_intent(question)
            and not KeywordRetriever._has_locked_document_context(question, chunks)
        ):
            field_aliases = field_aliases.difference(label_aliases)
        return tuple(
            QueryTerm(term, section_score=4 if term in field_aliases else 2)
            for term in sorted(meaningful_terms | field_aliases, key=lambda term: (-len(term), term))
        )

    @staticmethod
    def _is_document_title_term(term: str, chunks: list[EvidenceChunk]) -> bool:
        """Keep a document name for scoping, never as the sole evidence match."""
        title_terms = {
            title_term
            for chunk in chunks
            for title_term in LATIN_TERM.findall(chunk.document_title.casefold())
        }
        return term in title_terms

    @staticmethod
    def _label_section_aliases(question: str, chunks: list[EvidenceChunk]) -> frozenset[str]:
        searchable_sections = " ".join(" ".join(chunk.section_path) for chunk in chunks).casefold()
        return frozenset(
            alias.casefold()
            for intent in detect_section_intents(question)
            for alias in intent.section_aliases
            if alias.isascii() and alias.casefold() in searchable_sections
        )

    @staticmethod
    def _has_chinese_label_intent(question: str) -> bool:
        normalized_question = normalize_intent_text(question)
        return any(
            any(
                not alias.isascii()
                and normalize_intent_text(alias) in normalized_question
                for alias in intent.query_aliases
            )
            for intent in detect_section_intents(question)
        )

    @staticmethod
    def _has_locked_document_context(question: str, chunks: list[EvidenceChunk]) -> bool:
        """Require an explicit selected or named document for Chinese intent expansion."""
        if len({chunk.document_title for chunk in chunks}) != 1:
            return False

        normalized_question = normalize_intent_text(question)
        normalized_title = normalize_intent_text(chunks[0].document_title)
        if normalized_title and normalized_title in normalized_question:
            return True

        question_terms = set(LATIN_TERM.findall(question.casefold()))
        title_terms = {
            term
            for term in LATIN_TERM.findall(chunks[0].document_title.casefold())
            if len(term) >= 4 and term not in {"drug", "label", "openfda"}
        }
        if question_terms.intersection(title_terms):
            return True

        return not KeywordRetriever._contains_unrecognized_chinese_entity(question)

    @staticmethod
    def _contains_unrecognized_chinese_entity(question: str) -> bool:
        """Reject an unmatched Chinese medicine name instead of using a selected label."""
        remaining = normalize_intent_text(question)
        for intent in detect_section_intents(question):
            for alias in intent.query_aliases:
                if not alias.isascii():
                    remaining = remaining.replace(normalize_intent_text(alias), "")
        for filler in _CHINESE_ENTITY_FILLERS:
            remaining = remaining.replace(normalize_intent_text(filler), "")
        return bool(CHINESE_TEXT.search(remaining))

    @staticmethod
    def _score(chunk: EvidenceChunk, query_terms: tuple[QueryTerm, ...]) -> tuple[int, list[str]]:
        chunk_text = chunk.text.casefold()
        section_text = " ".join(chunk.section_path).casefold()
        direct_score = 0
        direct_matches: list[str] = []

        for term in query_terms:
            term_score = 0
            if KeywordRetriever._term_matches(term.value, chunk_text):
                term_score += term.text_score
            if KeywordRetriever._term_matches(term.value, section_text):
                term_score += term.section_score

            if term_score:
                direct_score += term_score
                direct_matches.append(term.value)

        # A document title identifies the medicine, but cannot on its own make
        # every chunk in that document responsive to the user's question.
        if not direct_score:
            return 0, []

        return direct_score, direct_matches

    @staticmethod
    def _term_matches(term: str, text: str) -> bool:
        if LATIN_TERM.fullmatch(term):
            return re.search(rf"(?<![a-z0-9-]){re.escape(term)}(?![a-z0-9-])", text) is not None
        return term in text

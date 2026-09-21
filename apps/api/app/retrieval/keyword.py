"""A small, explainable keyword retriever for traceable evidence chunks."""

from dataclasses import dataclass
import re
from typing import Iterable

from app.ingestion.markdown import EvidenceChunk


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
    def _structured_sections(question: str, chunks: list[EvidenceChunk]) -> frozenset[str]:
        searchable_sections = " ".join(" ".join(chunk.section_path) for chunk in chunks).casefold()
        return frozenset(
            alias.casefold()
            for phrase, aliases in STRUCTURED_FIELD_ALIASES.items()
            if phrase in question
            for alias in aliases
            if alias.casefold() in searchable_sections
        )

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
            if normalized_candidate in searchable_text:
                terms.add(normalized_candidate)

        meaningful_terms = {
            term
            for term in terms
            if not any(term != other and term in other for other in terms)
        }
        field_aliases = KeywordRetriever._structured_sections(question, chunks)
        return tuple(
            QueryTerm(term, section_score=4 if term in field_aliases else 2)
            for term in sorted(meaningful_terms | field_aliases, key=lambda term: (-len(term), term))
        )

    @staticmethod
    def _score(chunk: EvidenceChunk, query_terms: tuple[QueryTerm, ...]) -> tuple[int, list[str]]:
        chunk_text = chunk.text.casefold()
        section_text = " ".join(chunk.section_path).casefold()
        direct_score = 0
        direct_matches: list[str] = []

        for term in query_terms:
            term_score = 0
            if term.value in chunk_text:
                term_score += term.text_score
            if term.value in section_text:
                term_score += term.section_score

            if term_score:
                direct_score += term_score
                direct_matches.append(term.value)

        # A document title identifies the medicine, but cannot on its own make
        # every chunk in that document responsive to the user's question.
        if not direct_score:
            return 0, []

        return direct_score, direct_matches

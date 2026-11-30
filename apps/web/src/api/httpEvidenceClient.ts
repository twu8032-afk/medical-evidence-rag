import type { AnswerResponse, AnswerStatus, Citation, CitationDetail, EvidenceClient, RetrievalStrategy, SearchFilters } from './evidence'

interface ApiSearchResult {
  citation_id: string
  score: number
  matched_terms: string[]
  document_title: string
  organization: string
  document_type: string
  version: string
  effective_date: string
  section_path: string[]
  page_start: number | null
  page_end: number | null
  excerpt: string
  source_url: string
}

interface ApiSearchResponse {
  query: string
  strategy: RetrievalStrategy
  results: ApiSearchResult[]
}

interface ApiAnswerClaim {
  text: string
  citation_ids: string[]
}

interface ApiAnswerResponse extends ApiSearchResponse {
  status: AnswerStatus
  detail: string
  answer: string | null
  claims: ApiAnswerClaim[]
}

interface ApiCitationResponse {
  citation_id: string
  text: string
  section_text: string
  license_notice: string
}

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

function apiAnswerPayload(query: string, filters: SearchFilters): Record<string, string> {
  const payload: Record<string, string> = {
    query: query.trim(),
    strategy: filters.retrievalStrategy,
  }
  if (filters.documentType !== 'all') payload.document_type = filters.documentType
  if (filters.organization !== 'all') payload.organization = filters.organization
  if (filters.version !== 'all') payload.version = filters.version
  if (filters.effectiveDate !== 'all') payload.effective_date = filters.effectiveDate
  return payload
}

function documentTypeLabel(documentType: string): string {
  const labels: Record<string, string> = {
    drug_label: '药品说明书',
    clinical_guideline: '临床指南',
    regulatory_notice: '监管公告',
  }
  return labels[documentType] ?? documentType
}

function citationFromApi(result: ApiSearchResult): Citation {
  return {
    id: result.citation_id,
    score: result.score,
    matchedTerms: result.matched_terms,
    documentTitle: result.document_title,
    organization: result.organization,
    documentType: documentTypeLabel(result.document_type),
    version: result.version,
    effectiveDate: result.effective_date,
    sectionPath: result.section_path.join(' / '),
    pageStart: result.page_start,
    pageEnd: result.page_end,
    excerpt: result.excerpt,
    sourceUrl: result.source_url,
  }
}

export const httpEvidenceClient: EvidenceClient = {
  async answer(query, filters, signal): Promise<AnswerResponse> {
    const response = await fetch(`${apiBaseUrl}/api/answers`, {
      method: 'POST',
      cache: 'no-store',
      signal,
      headers: {
        'Cache-Control': 'no-cache, no-store, max-age=0',
        'Content-Type': 'application/json',
        Pragma: 'no-cache',
      },
      body: JSON.stringify(apiAnswerPayload(query, filters)),
    })
    if (!response.ok) throw new Error('Evidence search failed')

    const payload = await response.json() as ApiAnswerResponse
    const citations = payload.results.map(citationFromApi)
    return {
      status: payload.status,
      query: payload.query,
      retrievalStrategy: payload.strategy,
      detail: payload.detail,
      answer: payload.answer,
      claims: payload.claims.map((claim) => ({ text: claim.text, citationIds: claim.citation_ids })),
      citations,
    }
  },
}

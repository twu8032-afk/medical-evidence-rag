import type { AnswerResponse, Citation, CitationDetail, EvidenceClient, RetrievalStrategy, SearchFilters } from './evidence'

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

interface ApiCitationResponse {
  citation_id: string
  text: string
  section_text: string
  license_notice: string
}

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

function apiFilters(filters: SearchFilters): URLSearchParams {
  const params = new URLSearchParams()
  params.set('strategy', filters.retrievalStrategy)
  if (filters.documentType !== 'all') params.set('document_type', filters.documentType)
  if (filters.organization !== 'all') params.set('organization', filters.organization)
  if (filters.version !== 'all') params.set('version', filters.version)
  if (filters.effectiveDate !== 'all') params.set('effective_date', filters.effectiveDate)
  return params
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
  async answer(query, filters): Promise<AnswerResponse> {
    const params = apiFilters(filters)
    params.set('query', query.trim())
    const response = await fetch(`${apiBaseUrl}/api/evidence/search?${params.toString()}`)
    if (!response.ok) throw new Error('Evidence search failed')

    const payload = await response.json() as ApiSearchResponse
    const citations = payload.results.map(citationFromApi)
    return {
      status: citations.length ? 'answered' : 'insufficient_evidence',
      query: payload.query,
      retrievalStrategy: payload.strategy,
      detail: citations.length
        ? '以下为匹配到的已发布资料原文，请结合适用版本和完整来源核对。'
        : '当前已收录资料未检索到匹配原文。这不表示医学上不存在相关信息。',
      citations,
    }
  },

  async getCitation(citationId): Promise<CitationDetail> {
    const response = await fetch(`${apiBaseUrl}/api/citations/${encodeURIComponent(citationId)}`)
    if (!response.ok) throw new Error('Citation lookup failed')

    const payload = await response.json() as ApiCitationResponse
    return {
      id: payload.citation_id,
      text: payload.text,
      sectionText: payload.section_text,
      licenseNotice: payload.license_notice,
    }
  },
}

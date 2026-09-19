export type AnswerStatus = 'answered' | 'insufficient_evidence' | 'out_of_scope'

export interface SearchFilters {
  documentType: 'all' | string
  organization: 'all' | string
  version: 'all' | string
  effectiveDate: 'all' | string
}

export interface Citation {
  id: string
  score: number
  matchedTerms: string[]
  documentTitle: string
  organization: string
  documentType: string
  version: string
  effectiveDate: string
  sectionPath: string
  pageStart: number | null
  pageEnd: number | null
  excerpt: string
  sourceUrl: string
}

export interface CitationDetail {
  id: string
  text: string
  sectionText: string
  licenseNotice: string
}

export interface AnswerResponse {
  status: AnswerStatus
  query: string
  detail?: string
  citations: Citation[]
}

export interface EvidenceClient {
  answer(query: string, filters: SearchFilters): Promise<AnswerResponse>
  getCitation(citationId: string): Promise<CitationDetail>
}

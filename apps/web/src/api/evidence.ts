export type AnswerStatus = 'answered' | 'insufficient_evidence' | 'conflicting_sources' | 'out_of_scope'
export type RetrievalStrategy = 'keyword' | 'vector'

export interface SearchFilters {
  retrievalStrategy: RetrievalStrategy
  documentType: 'all' | string
  organization: 'all' | string
  version: 'all' | string
  effectiveDate: 'all' | string
}

export interface CitationPresentation {
  id: string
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

export interface Citation extends CitationPresentation {
  score: number
  matchedTerms: string[]
}

export interface CitationDetail {
  id: string
  text: string
  sectionText: string
  licenseNotice: string
}

export interface AnswerClaim {
  text: string
  citationIds: string[]
}

export interface AnswerResponse {
  status: AnswerStatus
  query: string
  retrievalStrategy: RetrievalStrategy
  detail?: string
  answer: string | null
  claims: AnswerClaim[]
  citations: Citation[]
}

export interface EvidenceClient {
  answer(query: string, filters: SearchFilters, signal?: AbortSignal): Promise<AnswerResponse>
}

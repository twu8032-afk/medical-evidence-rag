export type AnswerStatus = 'answered' | 'insufficient_evidence' | 'conflicting_sources' | 'out_of_scope'

export interface SearchFilters {
  documentType: 'all' | 'drug_label' | 'clinical_guideline'
  organization: 'all' | '示例药品资料中心' | '示例临床指南协作组'
  version: 'all' | '2024.03' | '2023.06'
  effectiveDate: 'all' | '2024-03-01' | '2023-06-15'
}

export interface Citation {
  id: string
  documentTitle: string
  organization: string
  documentType: '药品说明书' | '临床指南'
  version: string
  effectiveDate: string
  sectionPath: string
  page: number
  excerpt: string
  context: string
  sourceUrl: string
}

export interface AnswerResponse {
  status: AnswerStatus
  query: string
  summary: string
  detail?: string
  citations: Citation[]
}

export interface EvidenceClient {
  answer(query: string, filters: SearchFilters): Promise<AnswerResponse>
}

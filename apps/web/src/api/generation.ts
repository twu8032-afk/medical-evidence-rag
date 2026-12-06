import type { CitationPresentation, SearchFilters } from './evidence'

export type GenerationStatus = 'answered' | 'insufficient_evidence'

export interface GenerationClaim {
  text: string
  citationIds: string[]
}

export interface GenerationResponse {
  status: GenerationStatus
  claims: GenerationClaim[]
  limitations: string[]
  evidence: GenerationCitationEvidence[]
}

export interface GenerationCitationEvidence extends CitationPresentation {}

interface ApiGenerationClaim {
  text: string
  citation_ids: string[]
}

interface ApiGenerationResponse {
  status: GenerationStatus
  claims: ApiGenerationClaim[]
  limitations: string[]
  evidence: ApiGenerationEvidence[]
}

interface ApiGenerationEvidence {
  citation_id: string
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

interface ApiErrorDetail {
  detail?: {
    code?: unknown
    message?: unknown
  }
}

export class GenerationApiError extends Error {
  constructor(
    public readonly code: string | null,
    message: string,
    public readonly status: number,
  ) {
    super(message)
    this.name = 'GenerationApiError'
  }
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

async function apiError(response: Response): Promise<GenerationApiError> {
  let payload: ApiErrorDetail | null = null
  try {
    payload = await response.json() as ApiErrorDetail
  } catch {
    // Controlled error rendering does not need an error body.
  }
  const code = typeof payload?.detail?.code === 'string' ? payload.detail.code : null
  const message = typeof payload?.detail?.message === 'string' ? payload.detail.message : 'Generation request failed'
  return new GenerationApiError(code, message, response.status)
}

function isGenerationResponse(payload: unknown): payload is ApiGenerationResponse {
  if (!payload || typeof payload !== 'object') return false
  const response = payload as Partial<ApiGenerationResponse>
  return (response.status === 'answered' || response.status === 'insufficient_evidence')
    && Array.isArray(response.claims)
    && Array.isArray(response.limitations)
    && Array.isArray(response.evidence)
    && response.claims.every((claim) => {
      if (!claim || typeof claim !== 'object') return false
      const item = claim as Partial<ApiGenerationClaim>
      return typeof item.text === 'string'
        && Array.isArray(item.citation_ids)
        && item.citation_ids.every((citationId) => typeof citationId === 'string')
    })
    && response.limitations.every((limitation) => typeof limitation === 'string')
    && response.evidence.every((evidence) => {
      if (!evidence || typeof evidence !== 'object') return false
      const item = evidence as Partial<ApiGenerationEvidence>
      return typeof item.citation_id === 'string'
        && typeof item.document_title === 'string'
        && typeof item.organization === 'string'
        && typeof item.document_type === 'string'
        && typeof item.version === 'string'
        && typeof item.effective_date === 'string'
        && Array.isArray(item.section_path)
        && item.section_path.every((section) => typeof section === 'string')
        && (typeof item.page_start === 'number' || item.page_start === null)
        && (typeof item.page_end === 'number' || item.page_end === null)
        && typeof item.excerpt === 'string'
        && typeof item.source_url === 'string'
    })
}

export const httpGenerationClient = {
  async generate(query: string, filters: SearchFilters, signal?: AbortSignal): Promise<GenerationResponse> {
    const response = await fetch(`${apiBaseUrl}/api/answers/generate`, {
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
    if (!response.ok) throw await apiError(response)

    const payload = await response.json() as unknown
    if (!isGenerationResponse(payload)) {
      throw new GenerationApiError(null, 'Generation response was invalid', response.status)
    }
    return {
      status: payload.status,
      claims: payload.claims.map((claim) => ({ text: claim.text, citationIds: claim.citation_ids })),
      limitations: payload.limitations,
      evidence: payload.evidence.map((evidence) => ({
        id: evidence.citation_id,
        documentTitle: evidence.document_title,
        organization: evidence.organization,
        documentType: evidence.document_type,
        version: evidence.version,
        effectiveDate: evidence.effective_date,
        sectionPath: evidence.section_path.join(' / '),
        pageStart: evidence.page_start,
        pageEnd: evidence.page_end,
        excerpt: evidence.excerpt,
        sourceUrl: evidence.source_url,
      })),
    }
  },
}

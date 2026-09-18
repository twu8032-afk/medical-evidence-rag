export interface HealthStatus {
  status: 'ok' | 'unavailable'
  service: 'api'
  request_id: string
  database: 'connected' | 'unavailable'
}

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

export async function getHealthStatus(): Promise<HealthStatus> {
  const response = await fetch(`${apiBaseUrl}/api/health`)
  if (!response.ok) {
    throw new Error('API health check failed')
  }
  return response.json() as Promise<HealthStatus>
}

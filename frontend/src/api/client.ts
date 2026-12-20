export class ApiError extends Error {
  status: number
  code: string
  fields: Record<string, string[]>

  constructor(status: number, code: string, message: string, fields: Record<string, string[]> = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fields = fields
  }
}

const csrfToken = () => /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ''

export async function request<T>(
  path: string,
  {
    method = 'GET',
    body,
    organisationId,
    establishmentId,
  }: {
    method?: string
    body?: unknown
    organisationId?: string
    establishmentId?: string | null
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {}
  if (organisationId) headers['X-Organisation-Id'] = organisationId
  if (establishmentId) headers['X-Establishment-Id'] = establishmentId
  if (method !== 'GET') {
    if (!csrfToken()) await fetch('/api/v1/auth/csrf')
    headers['X-CSRFToken'] = csrfToken()
    headers['Content-Type'] = 'application/json'
  }
  const response = await fetch(`/api/v1/${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(response.status, data.code ?? 'ERREUR', data.message ?? '', data.fields)
  }
  return data as T
}

export class ApiError extends Error {
  status: number
  code: string
  fields: Record<string, string[]>
  /** Corps complet de la réponse, pour les erreurs qui portent des données (doublons…). */
  data: Record<string, unknown>

  constructor(
    status: number,
    code: string,
    message: string,
    fields: Record<string, string[]> = {},
    data: Record<string, unknown> = {},
  ) {
    super(message)
    this.status = status
    this.code = code
    this.fields = fields
    this.data = data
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
    extraHeaders = {},
  }: {
    method?: string
    body?: unknown
    organisationId?: string
    establishmentId?: string | null
    /** Par exemple Idempotency-Key sur la création d'un encaissement. */
    extraHeaders?: Record<string, string>
  } = {},
): Promise<T> {
  const headers: Record<string, string> = { ...extraHeaders }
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
  // null et non undefined : React Query refuse une donnée undefined.
  if (response.status === 204) return null as T
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(response.status, data.code ?? 'ERREUR', data.message ?? '', data.fields, data)
  }
  return data as T
}

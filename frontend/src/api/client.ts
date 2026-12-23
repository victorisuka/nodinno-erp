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

/**
 * En-têtes propres à un module : il les ajoute à ses routes au moment de l'appel, et apprend les
 * refus qui le concernent. Le client ne connaît ni terminal ni code PIN.
 */
type Extension = {
  prefix: string
  headers: (organisationId: string, establishmentId: string) => Record<string, string>
  refused: (code: string) => void
}
const extensions: Extension[] = []
export const extendRequests = (extension: Extension) => { extensions.push(extension) }

/** En-têtes ajoutés par les modules à cette route. */
export function moduleHeaders(path: string, organisationId: string, establishmentId: string): Record<string, string> {
  return Object.assign({}, ...extensions.filter((e) => path.startsWith(e.prefix)).map((e) => e.headers(organisationId, establishmentId)))
}

export type Call = {
  path: string
  method: string
  body?: unknown
  organisationId?: string
  establishmentId?: string | null
  headers: Record<string, string>
}
/** Peut répondre à la place du serveur (mode hors ligne) ; sans elle, tout part sur le réseau. */
type Gateway = (call: Call, send: (signal?: AbortSignal) => Promise<unknown>) => Promise<unknown>
let gateway: Gateway | undefined
export const throughGateway = (value: Gateway | undefined) => { gateway = value }

const csrfToken = () => /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ''

type Options = {
  method?: string
  body?: unknown
  organisationId?: string
  establishmentId?: string | null
  /** Par exemple Idempotency-Key sur la création d'un encaissement. */
  extraHeaders?: Record<string, string>
}

export function request<T>(path: string, options: Options = {}): Promise<T> {
  if (!gateway) return send<T>(path, options)
  const { method = 'GET', extraHeaders: headers = {}, ...rest } = options
  return gateway({ path, method, headers, ...rest }, (signal) => send(path, options, signal)) as Promise<T>
}

/** Toujours par le réseau, quoi que dise la passerelle. */
export async function send<T>(
  path: string,
  { method = 'GET', body, organisationId, establishmentId, extraHeaders = {} }: Options = {},
  signal?: AbortSignal,
): Promise<T> {
  const extended = extensions.filter((e) => path.startsWith(e.prefix))
  const headers: Record<string, string> = {}
  // Lus avant toute attente : la requête part au nom de qui l'a demandée.
  if (organisationId && establishmentId) Object.assign(headers, moduleHeaders(path, organisationId, establishmentId))
  Object.assign(headers, extraHeaders)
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
    ...(signal ? { signal } : {}),
  })
  // null et non undefined : React Query refuse une donnée undefined.
  if (response.status === 204) return null as T
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    extended.forEach((e) => e.refused(data.code))
    throw new ApiError(response.status, data.code ?? 'ERREUR', data.message ?? '', data.fields, data)
  }
  return data as T
}

import { ApiError, moduleHeaders, request } from '@/api/client'

type Context = { organisationId: string; establishmentId: string | null }

/** Fichier servi par l'API : il faut les en-têtes du contexte, pas un simple lien. */
async function fetchFile(path: string, context: Context, body?: unknown) {
  const csrf = /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ''
  if (body !== undefined && !csrf) await request('auth/csrf')
  const headers: Record<string, string> = { 'X-Organisation-Id': context.organisationId }
  if (context.establishmentId) {
    headers['X-Establishment-Id'] = context.establishmentId
    Object.assign(headers, moduleHeaders(path, context.organisationId, context.establishmentId))
  }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    headers['X-CSRFToken'] = /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ''
  }
  const response = await fetch(`/api/v1/${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new ApiError(response.status, data.code ?? 'ERREUR', data.message ?? '', data.fields, data)
  }
  return response
}

export async function openPdf(path: string, context: Context, body?: unknown) {
  const response = await fetchFile(path, context, body)
  window.open(URL.createObjectURL(await response.blob()), '_blank')
}

/** Image servie par l'API, à montrer dans une page. Vide quand l'API n'a rien à montrer (204). */
export async function imageUrl(path: string, context: Context) {
  const response = await fetchFile(path, context)
  if (response.status === 204) return ''
  return URL.createObjectURL(await response.blob())
}

/** Enregistre un fichier sous le nom donné par l'API. */
export async function download(path: string, context: Context, body?: unknown) {
  const response = await fetchFile(path, context, body)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await response.blob())
  link.download = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ?? 'export.xlsx'
  link.click()
}

/** Montant avec sa devise, toujours (principes communs des écrans, section 10). */
export function amount(value: string | number | null | undefined, currency: string) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return `${number.toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`
}

/** Envoie un fichier (relevé…) avec les en-têtes du contexte et le jeton CSRF. */
export async function upload<T>(
  path: string,
  context: { organisationId: string; establishmentId: string | null },
  form: FormData,
  signal?: AbortSignal,
): Promise<T> {
  if (!/(?:^|; )csrftoken=/.test(document.cookie)) await request('auth/csrf')
  const headers: Record<string, string> = {
    'X-Organisation-Id': context.organisationId,
    'X-CSRFToken': /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? '',
  }
  if (context.establishmentId) headers['X-Establishment-Id'] = context.establishmentId
  const response = await fetch(`/api/v1/${path}`, { method: 'POST', headers, body: form, ...(signal ? { signal } : {}) })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(response.status, data.code ?? 'ERREUR', data.message ?? '', data.fields, data)
  return data as T
}

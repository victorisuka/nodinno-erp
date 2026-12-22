import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount, openPdf } from './billing'

type Schemas = components['schemas']
type Owing = Schemas['StatementOwing']
type Result = Schemas['StatementBatchResult']
type Item = Schemas['StatementBatchItemInput']

const PACK = 20 // Un PDF par client : une longue liste part par paquets.

/** Du mois en cours ; dans les dix premiers jours, le mois précédent compris. */
function firstDay(now = new Date()) {
  const month = new Date(now.getFullYear(), now.getMonth() - (now.getDate() <= 10 ? 1 : 0), 1)
  return `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, '0')}-01`
}

/** Relevés envoyés en une fois aux clients qui doivent (décision 0045). */
export function StatementsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [start, setStart] = useState(firstDay)
  const [end, setEnd] = useState('')
  const query = new URLSearchParams({ ...(start && { from: start }), ...(end && { to: end }) })
  const owing = useHereQuery<Owing[]>(`socle/statement-sendings/owing?${query}`)
  const title = t('menu.socle.statements')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title}>
      <p className="text-sm">{t('statements.intro')}</p>
      <div className="form-grid">
        <Field type="date" label={t('account.from')} value={start} onChange={(e) => setStart(e.target.value)} />
        <Field type="date" label={t('account.to')} value={end} onChange={(e) => setEnd(e.target.value)} />
      </div>
      <ErrorMessage error={owing.error} />
      {owing.data && <Batch key={`${start}${end}`} rows={owing.data} start={start} end={end} />}
      <History />
    </AdminPage>
  )
}

function Batch({ rows, start, end }: { rows: Owing[]; start: string; end: string }) {
  const { t } = useTranslation()
  // Coché d'office : une adresse, et aucun relevé déjà parti pour cette période.
  const [ticked, setTicked] = useState<Record<string, boolean>>({})
  const [emails, setEmails] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [results, setResults] = useState<(Result & { name: string })[] | null>(null)
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [failure, setFailure] = useState<unknown>(null)
  // Sans e-mail sur la fiche, l'adresse du dernier relevé est reproposée.
  const typed = (r: Owing) => emails[r.customer_id] ?? r.last?.email ?? ''
  const emailOf = (r: Owing) => r.email || typed(r).trim()
  const isTicked = (r: Owing) => !!emailOf(r) && (ticked[r.customer_id] ?? !r.sent)
  const chosen = rows.filter(isTicked)
  const post = useOrgMutation<Result[], Item[]>((items) => ({
    path: 'socle/statement-sendings', here: true, body: { start: start || null, end: end || null, message, items },
  }))
  async function send() {
    if (!window.confirm(t('statements.confirm', { count: chosen.length }))) return
    const items = chosen.map((r) => ({ customer_id: r.customer_id, email: emailOf(r), again: r.sent }))
    const names = new Map(rows.map((r) => [r.customer_id, r.customer_name]))
    const found: (Result & { name: string })[] = []
    setFailure(null)
    setResults(null)
    try {
      for (let i = 0; i < items.length; i += PACK) {
        setProgress({ done: i, total: items.length })
        const made = await post.mutateAsync(items.slice(i, i + PACK))
        found.push(...made.map((r) => ({ ...r, name: names.get(r.customer_id) ?? '' })))
      }
      setTicked({})
      setMessage('')
    } catch (error) {
      setFailure(error) // Les paquets déjà partis le restent : la liste rechargée les montre.
    } finally {
      setProgress(null)
      setResults(found)
    }
  }
  const sent = results?.filter((r) => r.done).length ?? 0
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-medium">{t('statements.owing', { count: rows.length })}</h2>
      {rows.length === 0 && <p>{t('statements.none')}</p>}
      <ul className="divide-y">
        {rows.map((r) => (
          <li key={r.customer_id} className="flex flex-wrap items-center gap-3 py-2">
            <input type="checkbox" aria-label={r.customer_name} checked={isTicked(r)} disabled={!emailOf(r) || !!progress}
              onChange={(e) => setTicked({ ...ticked, [r.customer_id]: e.target.checked })} />
            <div>
              <Link className="font-medium underline" to={`/clients/${r.customer_id}`}>{r.customer_name}</Link>
              {' '}· <strong>{r.balances.map((b) => amount(b.amount, b.currency)).join(' ; ')}</strong>
              {r.email && ` · ${r.email}`}
              {r.language === 'en' && ` · ${t('statements.english')}`}
              {r.last && (
                <p className={r.last.status === 'echec' ? 'text-sm text-red-700' : 'text-sm'}>
                  {t('statements.last', { date: showDates(r.last.day), status: t(`account.send.statuses.${r.last.status}`) })}
                </p>
              )}
              {!r.email && (
                <Field type="email" label={t('statements.missing')} value={typed(r)}
                  onChange={(e) => setEmails({ ...emails, [r.customer_id]: e.target.value })} />
              )}
            </div>
          </li>
        ))}
      </ul>
      {rows.length > 0 && (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void send() }}>
          <label className="block space-y-1 text-sm font-medium">
            {t('statements.message')}
            <textarea className="w-full rounded border border-neutral-300 bg-white p-2 font-normal" rows={2} maxLength={1000} value={message} onChange={(e) => setMessage(e.target.value)} />
          </label>
          <Button type="submit" variant="primary" disabled={!chosen.length || !!progress}>
            {progress ? t('statements.progress', progress) : t('statements.send', { count: chosen.length })}
          </Button>
        </form>
      )}
      <ErrorMessage error={failure} />
      {results && (
        <div role="status">
          {sent > 0 && <p>{t('statements.queued', { count: sent })}</p>}
          <ul className="text-sm text-red-700">
            {results.filter((r) => !r.done).map((r) => <li key={r.customer_id}>{r.name} : {r.message}</li>)}
          </ul>
        </div>
      )}
    </section>
  )
}

function History() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [failed, setFailed] = useState(false)
  const list = useHereQuery<Schemas['StatementSendingRow'][]>(`socle/statement-sendings${failed ? '?status=echec' : ''}`)
  const [pdfError, setPdfError] = useState<unknown>(null)
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('account.send.history')}</h2>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={failed} onChange={(e) => setFailed(e.target.checked)} />
        {t('statements.failedOnly')}
      </label>
      {list.data?.length === 0 && <p className="text-sm">{t('statements.noHistory')}</p>}
      <ul className="text-sm">
        {list.data?.map((s) => (
          <li key={s.id}>
            <button type="button" className="underline" onClick={() => {
              setPdfError(null)
              openPdf(`socle/statement-sendings/${s.id}/pdf`, { organisationId, establishmentId }).catch(setPdfError)
            }}>{t('account.send.on', { date: showDates(s.day) })}</button>
            {' '}· <Link className="underline" to={`/clients/${s.customer_id}`}>{s.customer_name}</Link>
            {' '}· {s.email} · {t(`account.send.statuses.${s.status}`)}
          </li>
        ))}
      </ul>
      <ErrorMessage error={list.error ?? pdfError} />
    </section>
  )
}

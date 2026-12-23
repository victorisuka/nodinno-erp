import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { DOCUMENT_STATUSES, DOCUMENT_TONES, type DocumentSummary, type ReplayReport, type SourceDocument, type SourceDocumentPage } from './model'
import { LedgerFrame } from './shared'

/** E155 : pièces reçues des modules, anomalies à corriger et à rejouer (Comptabilité, 6.2). */
export function DocumentsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  const summary = useHereQuery<DocumentSummary>('accounting/source-documents/summary')
  const list = useHereQuery<SourceDocumentPage>(`accounting/source-documents?${query}`)
  const [picked, setPicked] = useState<string[]>([])
  const [discarding, setDiscarding] = useState(false)
  const done = () => { setPicked([]); setDiscarding(false) }
  const replay = useOrgMutation<ReplayReport, string[] | null>((ids) => ({ path: 'accounting/source-documents/replay', here: true, body: ids ? { ids } : {} }), done)
  const discard = useOrgMutation<unknown, string>((reason) => ({ path: 'accounting/source-documents/discard', here: true, body: { ids: picked, reason } }), done)
  const mayReplay = canHere('source_document.replay')
  const mayDiscard = canHere('source_document.discard')
  function filter(values: Record<string, string>) {
    const next = new URLSearchParams(params)
    for (const [name, value] of Object.entries(values)) {
      if (value) next.set(name, value)
      else next.delete(name)
    }
    if (!('page' in values)) next.delete('page')
    done()
    setParams(next, { replace: true })
  }
  const data = summary.data
  const rows = list.data?.results ?? []
  // Une pièce comptée ne se rejoue ni ne s'écarte : seules les autres se cochent.
  const open = (row: SourceDocument) => row.status === 'en_anomalie' || (mayReplay && row.status === 'ecartee')
  const choices = rows.filter(open).map((r) => r.id)
  const onlyAnomalies = rows.filter((r) => picked.includes(r.id)).every((r) => r.status === 'en_anomalie')
  return (
    <LedgerFrame title={t('menu.accounting.documents')} help={t('accounting.document.help')} loading={!!establishmentId && (summary.isPending || list.isPending)} error={summary.error ?? list.error}
      actions={mayReplay && !!data?.anomalies && <Button variant="primary" disabled={replay.isPending} onClick={() => replay.mutate(null)}>{t('accounting.document.replayAll')}</Button>}>
      {() => data && (
        <>
          {!data.active && <p>{t('accounting.document.inactive')}</p>}
          <p role="status" className="flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={data.anomalies ? 'critical' : 'good'}>{t('accounting.document.anomalyCount', { count: data.anomalies })}</Badge>
            {data.waiting > 0 && <Badge tone="info">{t('accounting.document.waitingCount', { count: data.waiting })}</Badge>}
            {data.late > 0 && <Badge tone="warning">{t('accounting.document.lateCount', { count: data.late })}</Badge>}
            {data.drafts > 0 && canHere('posting_rule.view') && <Link className="underline" to="/regles-imputation">{t('accounting.document.ruleDrafts', { count: data.drafts })}</Link>}
          </p>
          {replay.data && <p role="status" className="text-sm">{t('accounting.document.replayed', { done: replay.data.booked, failed: replay.data.failed })}</p>}
          <ErrorMessage error={replay.error} />
          {data.reasons.length > 0 && (
            <section>
              <CardTitle>{t('accounting.document.toFix')}</CardTitle>
              <ul className="divide-y text-sm">
                {data.reasons.map((r) => (
                  <li key={r.code + r.reason} className="flex flex-wrap items-center justify-between gap-3 py-2">
                    <span>{r.reason}</span>
                    <Button aria-label={t('accounting.document.showReason', { reason: r.reason })} onClick={() => filter({ status: 'en_anomalie', code: r.code })}>{t('accounting.document.count', { count: r.count })}</Button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section className="grid gap-3 sm:grid-cols-2">
            <Field type="search" label={t('accounting.document.search')} placeholder={t('accounting.document.searchHint')} value={params.get('search') ?? ''} onChange={(e) => filter({ search: e.target.value })} />
            <Select label={t('accounting.document.status')} value={params.get('late') ? 'late' : params.get('status') ?? ''}
              onChange={(e) => filter({ code: '', ...(e.target.value === 'late' ? { status: '', late: 'true' } : { status: e.target.value, late: '' }) })}>
              <option value="">{t('accounting.document.allStatuses')}</option>
              {DOCUMENT_STATUSES.map((s) => <option key={s} value={s}>{t(`accounting.document.statuses.${s}`)}</option>)}
              <option value="late">{t('accounting.document.late')}</option>
            </Select>
          </section>
          {(params.get('entry') || params.get('code')) && <p><Button onClick={() => filter({ entry: '', code: '' })}>{t('accounting.document.showAll')}</Button></p>}
          {picked.length > 0 && (
            <section className="space-y-3">
              <div className="flex flex-wrap gap-2">
                {mayReplay && <Button variant="primary" disabled={replay.isPending} onClick={() => replay.mutate(picked)}>{t('accounting.document.replayMany', { count: picked.length })}</Button>}
                {mayDiscard && onlyAnomalies && !discarding && <Button onClick={() => setDiscarding(true)}>{t('accounting.document.discardMany', { count: picked.length })}</Button>}
              </div>
              {discarding && (
                <Form pending={discard.isPending} error={discard.error} submit={t('accounting.document.discard')} onSubmit={(v) => discard.mutate(v.reason)}>
                  <p className="text-sm">{t('accounting.document.discardHelp')}</p>
                  <Field name="reason" label={t('accounting.document.discardReason')} maxLength={300} required />
                  <Button onClick={() => setDiscarding(false)}>{t('common.cancel')}</Button>
                </Form>
              )}
            </section>
          )}
          {rows.length === 0 && <p>{t([...params.keys()].some((k) => k !== 'page') ? 'accounting.document.noMatch' : 'accounting.document.none')}</p>}
          {(mayReplay || mayDiscard) && choices.length > 1 && (
            <label className="flex gap-2 text-sm"><input type="checkbox" checked={choices.every((id) => picked.includes(id))} onChange={(e) => setPicked(e.target.checked ? choices : [])} /> {t('accounting.document.pickPage')}</label>
          )}
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id} className="flex items-start gap-3">
                {(mayReplay || mayDiscard) && open(row) && (
                  <input type="checkbox" className="mt-1" aria-label={t('accounting.document.pick', { label: name(row) })} checked={picked.includes(row.id)}
                    onChange={(e) => setPicked(e.target.checked ? [...picked, row.id] : picked.filter((id) => id !== row.id))} />
                )}
                <Line row={row} />
              </li>
            ))}
          </ul>
          {(page > 1 || list.data?.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => filter({ page: String(page - 1) })}>{t('common.previous')}</Button>
              <Button disabled={!list.data?.next} onClick={() => filter({ page: String(page + 1) })}>{t('common.next')}</Button>
            </div>
          )}
          {data.control.length > 0 && <Control rows={data.control} />}
        </>
      )}
    </LedgerFrame>
  )
}

const name = (row: SourceDocument) => [row.label, row.number].filter(Boolean).filter((text, i, all) => i === 0 || !all[0].includes(text)).join(' ')

function Line({ row }: { row: SourceDocument }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 space-y-1">
        <p className="flex flex-wrap items-center gap-2">
          <strong>{name(row) || t(`accounting.document.modules.${row.module}`)}</strong>
          <Badge tone={DOCUMENT_TONES[row.status]}>{t(`accounting.document.statuses.${row.status}`)}</Badge>
          {row.late && <Badge tone="warning">{t('accounting.document.late')}</Badge>}
        </p>
        <p className="text-sm text-neutral-600">{[showDates(row.day), t(`accounting.document.modules.${row.module}`), row.customer, row.establishment].filter(Boolean).join(' · ')}</p>
        {row.reason && <p className="text-sm">{row.reason}</p>}
        {row.entry_id && (
          <p className="text-sm">
            {canHere('journal_entry.view') ? <Link className="underline" to={`/ecritures/${row.entry_id}`}>{row.entry_reference}</Link> : row.entry_reference}
            {row.grouped && ` ${t('accounting.document.grouped')}`}
          </p>
        )}
      </div>
      <strong className="tabular-nums">{row.currency && amount(row.amount, row.currency)}</strong>
    </div>
  )
}

/** Ce que les modules ont émis, contre ce qui est arrivé (RG-IMA-08). */
function Control({ rows }: { rows: DocumentSummary['control'] }) {
  const { t } = useTranslation()
  return (
    <section>
      <CardTitle>{t('accounting.document.control')}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left">
              <th className="py-2 pr-3">{t('accounting.document.day')}</th>
              <th className="py-2 pr-3">{t('accounting.document.module')}</th>
              <th className="py-2 pr-3 text-right">{t('accounting.document.sent')}</th>
              <th className="py-2 pr-3 text-right">{t('accounting.document.received')}</th>
              <th className="py-2">{t('accounting.document.result')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const same = r.published === r.received && r.published_total === r.received_total
              return (
                <tr key={r.day + r.module + r.currency} className="border-t">
                  <td className="py-2 pr-3">{showDates(r.day)}</td>
                  <td className="py-2 pr-3">{t(`accounting.document.modules.${r.module}`)}</td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums">{r.published}{r.currency && ` · ${amount(r.published_total, r.currency)}`}</td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums">{r.received}{r.currency && ` · ${amount(r.received_total, r.currency)}`}</td>
                  <td className="py-2"><Badge tone={same ? 'good' : 'warning'}>{t(same ? 'accounting.document.same' : 'accounting.document.different')}</Badge></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

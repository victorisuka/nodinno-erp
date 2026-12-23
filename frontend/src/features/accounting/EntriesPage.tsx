import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ENTRY_STATUSES, ENTRY_TONES, isDraft, useEntrySetup, useJournals, type EntryBatchRow, type EntryPage } from './model'
import { LedgerFrame } from './shared'

/** E157 : écritures, recherche, brouillard en attente et validation groupée (Comptabilité, 6.4). */
export function EntriesPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  // Les filtres restent dans l'adresse : on les retrouve au retour d'une écriture.
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  const list = useHereQuery<EntryPage>(`accounting/entries?${query}`)
  const setup = useEntrySetup()
  const journals = useJournals()
  const [picked, setPicked] = useState<string[]>([])
  const [report, setReport] = useState<EntryBatchRow[] | null>(null)
  const validate = useOrgMutation<EntryBatchRow[], Record<string, unknown>>((body) => ({ path: 'accounting/entries/validate', here: true, body }), (rows) => { setPicked([]); setReport(rows) })
  const may = canHere('journal_entry.validate')
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setPicked([])
    setParams(next, { replace: true })
  }
  const rows = list.data?.results ?? []
  const drafts = rows.filter(isDraft)
  const range = params.get('start') && params.get('end')
  const refused = report?.filter((r) => r.message) ?? []
  const waiting = setup.data && setup.data.drafts + setup.data.submitted
  return (
    <LedgerFrame title={t('menu.accounting.entries')} loading={!!establishmentId && (list.isPending || setup.isPending)} error={list.error ?? setup.error}
      actions={setup.data?.active && canHere('journal_entry.create') && <LinkButton variant="primary" to="/ecritures/nouvelle">{t('accounting.entry.new')}</LinkButton>}>
      {(situation) => (
        <>
          {!setup.data?.active && <p>{t('accounting.entry.inactive')}</p>}
          {!!waiting && (
            <p role="status" className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={setup.data!.late ? 'critical' : 'info'}>{t('accounting.entry.waitingCount', { count: waiting })}</Badge>
              {setup.data!.submitted > 0 && <span>{t('accounting.entry.submittedCount', { count: setup.data!.submitted })}</span>}
              {setup.data!.oldest_days !== null && setup.data!.oldest_days > 0 && <span>{t('accounting.entry.oldest', { count: setup.data!.oldest_days })}</span>}
            </p>
          )}
          <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <Field type="search" label={t('accounting.entry.search')} placeholder={t('accounting.entry.searchHint')} value={params.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
            <Select label={t('accounting.entry.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
              <option value="">{t('accounting.entry.allStatuses')}</option>
              {ENTRY_STATUSES.map((s) => <option key={s} value={s}>{t(`accounting.entry.statuses.${s}`)}</option>)}
            </Select>
            <Select label={t('accounting.entry.journal')} value={params.get('journal') ?? ''} onChange={(e) => filter('journal', e.target.value)}>
              <option value="">{t('accounting.entry.allJournals')}</option>
              {journals.data?.map((j) => <option key={j.id} value={j.id}>{j.code} {j.label}</option>)}
            </Select>
            <Field type="date" label={t('accounting.from')} value={params.get('start') ?? ''} onChange={(e) => filter('start', e.target.value)} />
            <Field type="date" label={t('accounting.to')} value={params.get('end') ?? ''} onChange={(e) => filter('end', e.target.value)} />
          </section>
          {may && (picked.length > 0 || (range && drafts.length > 0)) && (
            <div className="flex flex-wrap gap-2">
              {picked.length > 0 && <Button variant="primary" disabled={validate.isPending} onClick={() => { if (window.confirm(t('accounting.entry.validateManyConfirm', { count: picked.length }))) validate.mutate({ ids: picked }) }}>{t('accounting.entry.validateMany', { count: picked.length })}</Button>}
              {range && drafts.length > 0 && picked.length === 0 && (
                <Button disabled={validate.isPending} onClick={() => { if (window.confirm(t('accounting.entry.validateRangeConfirm'))) validate.mutate({ start: params.get('start'), end: params.get('end'), journal_id: params.get('journal') || null }) }}>{t('accounting.entry.validateRange')}</Button>
              )}
            </div>
          )}
          <ErrorMessage error={validate.error} />
          {report && (
            <section className="space-y-2">
              <CardTitle action={<Button onClick={() => setReport(null)}>{t('common.close')}</Button>}>{t('accounting.entry.reportDone', { count: report.length - refused.length })}</CardTitle>
              {refused.length > 0 && (
                <>
                  <p>{t('accounting.entry.reportRefused', { count: refused.length })}</p>
                  <ul className="divide-y text-sm">{refused.map((r) => <li key={r.id} className="py-2"><Link className="font-semibold underline" to={`/ecritures/${r.id}`}>{r.reference}</Link> {r.message}</li>)}</ul>
                </>
              )}
            </section>
          )}
          {rows.length === 0 && <p>{t([...params.keys()].some((k) => k !== 'page') ? 'accounting.entry.noMatch' : 'accounting.entry.none')}</p>}
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id} className="flex items-start gap-3">
                {may && isDraft(row) && (
                  <input type="checkbox" className="mt-1" aria-label={t('accounting.entry.pick', { reference: row.reference })} checked={picked.includes(row.id)}
                    onChange={(e) => setPicked(e.target.checked ? [...picked, row.id] : picked.filter((id) => id !== row.id))} />
                )}
                <div className="flex min-w-0 flex-1 flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <p className="flex flex-wrap items-center gap-2">
                      <Link className="font-semibold underline" to={`/ecritures/${row.id}`}>{row.reference}</Link>
                      <span>{row.label}</span>
                      <Badge tone={ENTRY_TONES[row.status]}>{t(`accounting.entry.statuses.${row.status}`)}</Badge>
                      {row.origin !== 'manuelle' && <Badge>{t(`accounting.entry.origins.${row.origin}`)}</Badge>}
                    </p>
                    <p className="text-sm text-neutral-600">{[showDates(row.entry_date), row.document_number, row.origin !== 'automatique' && row.created_by, row.file_count > 0 && t('accounting.entry.fileCount', { count: row.file_count })].filter(Boolean).join(' · ')}</p>
                  </div>
                  <strong className="tabular-nums">{amount(row.total, situation.currency)}</strong>
                </div>
              </li>
            ))}
          </ul>
          {(page > 1 || list.data?.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => filter('page', String(page - 1))}>{t('common.previous')}</Button>
              <Button disabled={!list.data?.next} onClick={() => filter('page', String(page + 1))}>{t('common.next')}</Button>
            </div>
          )}
        </>
      )}
    </LedgerFrame>
  )
}

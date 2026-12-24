import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { KeyEditor } from './KeyEditor'
import { ALLOCATION_TONES, useDepartments, useYears, type AllocationKey, type AllocationMonth, type AnalyticEntryPage, type CostAllocation, type Situation } from './model'
import { LedgerFrame } from './shared'

const MANAGE = 'analytic_entry.manage'

/** E171 : clés, répartitions du mois et reclassements (Comptabilité, 11.1). */
export function AnalyticsPage() {
  const { t } = useTranslation()
  return (
    <LedgerFrame title={t('menu.accounting.analytics')} help={t('accounting.analytic.help')}>
      {(situation) => (situation.ledger!.status === 'actif' ? <Content situation={situation} /> : <p>{t('accounting.entry.inactive')}</p>)}
    </LedgerFrame>
  )
}

function Content({ situation }: { situation: Situation }) {
  const keys = useHereQuery<AllocationKey[]>('accounting/allocation-keys')
  const rows = useHereQuery<CostAllocation[]>('accounting/allocations')
  if (keys.isPending || rows.isPending) return <Loading />
  if (!keys.data || !rows.data) return <ErrorMessage error={keys.error ?? rows.error} />
  return (
    <>
      {rows.data.length > 0 && <Month today={situation.today} />}
      <Allocations rows={rows.data} keys={keys.data} situation={situation} />
      <Keys rows={keys.data} situation={situation} />
      <Entries currency={situation.currency} />
    </>
  )
}

/** Où en sont les répartitions d'un mois, et les passer toutes. */
function Month({ today }: { today: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const years = useYears()
  const months = (years.data ?? []).flatMap((y) => y.periods).filter((p) => p.kind === 'mois' && p.status !== 'a_venir').sort((a, b) => b.starts_on.localeCompare(a.starts_on))
  // Le mois qui vient de finir est celui qu'on répartit ; à défaut, le plus récent.
  const usual = months.find((p) => p.status === 'ouverte' && p.ends_on < today) ?? months[0]
  const [chosen, setChosen] = useState('')
  const id = chosen || usual?.id
  const month = useHereQuery<AllocationMonth>(`accounting/periods/${id}/allocations`, !!id)
  const run = useOrgMutation<AllocationMonth>(() => ({ path: `accounting/periods/${id}/allocations`, here: true }))
  const data = month.data
  const late = data?.rows.some((r) => r.state !== 'a_jour')
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.analytic.month')}</CardTitle>
      <ErrorMessage error={years.error} />
      {months.length > 0 && (
        <div className="max-w-xs">
          <Select label={t('accounting.analytic.monthChoice')} value={id} onChange={(e) => { run.reset(); setChosen(e.target.value) }}>
            {months.map((p) => <option key={p.id} value={p.id}>{`${p.starts_on.slice(5, 7)}/${p.starts_on.slice(0, 4)}`}</option>)}
          </Select>
        </div>
      )}
      {month.isPending && !!id && <Loading />}
      <ErrorMessage error={month.error} />
      {data && (
        <>
          <ul className="divide-y">
            {data.rows.map((r) => (
              <li key={r.id} className="space-y-1 py-3">
                <span className="flex flex-wrap items-center justify-between gap-3">
                  <span className="flex flex-wrap items-center gap-2">{r.label} <Badge tone={ALLOCATION_TONES[r.state]}>{t(`accounting.analytic.states.${r.state}`)}</Badge></span>
                  <span className="tabular-nums">{amount(r.state === 'a_jour' ? r.written : r.planned, data.currency)}</span>
                </span>
                {r.state === 'a_refaire' && !r.problem && <span className="block text-sm text-neutral-600">{t('accounting.analytic.before', { amount: amount(r.written, data.currency) })}</span>}
                {r.problem && <span className="block text-sm text-amber-900">{r.problem}</span>}
              </li>
            ))}
          </ul>
          {!data.open && <p className="text-sm">{t('accounting.analytic.closed')}</p>}
          <ErrorMessage error={run.error} />
          {data.open && canHere(MANAGE) && late && <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate(undefined)}>{t('accounting.analytic.run', { month: data.name })}</Button>}
        </>
      )}
    </section>
  )
}

function Allocations({ rows, keys, situation }: { rows: CostAllocation[]; keys: AllocationKey[]; situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState<string | null>(null)
  const usable = keys.filter((k) => k.status === 'actif')
  const may = canHere(MANAGE)
  const form = (row?: CostAllocation) => <AllocationForm key={row?.id ?? 'new'} row={row} keys={usable} situation={situation} onDone={() => setOpen(null)} />
  return (
    <section className="space-y-3">
      <CardTitle action={may && usable.length > 0 && <Button onClick={() => setOpen(open === 'new' ? null : 'new')}>{t('accounting.analytic.addAllocation')}</Button>}>{t('accounting.analytic.allocations')}</CardTitle>
      {rows.length === 0 && <p className="text-sm">{t(usable.length ? 'accounting.analytic.noAllocation' : 'accounting.analytic.keyFirst')}</p>}
      {open === 'new' && form()}
      <ul className="divide-y">
        {rows.map((r) => (
          <li key={r.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p><strong>{r.label}</strong> {r.status !== 'actif' && <Badge>{t('accounting.journal.archived')}</Badge>}
                <span className="block text-sm text-neutral-600">{t('accounting.analytic.from', { place: r.establishment, department: r.department, accounts: r.accounts.join(', ') || t('accounting.analytic.allCharges'), key: r.key })}</span>
              </p>
              {may && (
                <div className="flex gap-2">
                  {r.status === 'actif' && <Button aria-label={t('accounting.party.editNamed', { name: r.label })} onClick={() => setOpen(open === r.id ? null : r.id)}>{t('accounting.edit')}</Button>}
                  <Toggle path={`accounting/allocations/${r.id}`} row={r} />
                </div>
              )}
            </div>
            {open === r.id && form(r)}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Archiver ou remettre en service une clé ou une répartition. */
function Toggle({ path, row }: { path: string; row: { label: string; status?: string; version?: number } }) {
  const { t } = useTranslation()
  const live = row.status === 'actif'
  const save = useOrgMutation(() => ({ path, method: 'PATCH', here: true, body: { version: row.version, status: live ? 'archive' : 'actif' } }))
  return (
    <>
      <Button disabled={save.isPending} aria-label={t(live ? 'accounting.party.archiveNamed' : 'accounting.party.restoreNamed', { name: row.label })} onClick={() => save.mutate(undefined)}>{t(live ? 'accounting.journal.archive' : 'accounting.journal.restore')}</Button>
      <ErrorMessage error={save.error} />
    </>
  )
}

function AllocationForm({ row, keys, situation, onDone }: { row?: CostAllocation; keys: AllocationKey[]; situation: Situation; onDone: () => void }) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const departments = useDepartments()
  const save = useOrgMutation<unknown, Record<string, string>>((v) => ({
    path: row ? `accounting/allocations/${row.id}` : 'accounting/allocations', method: row ? 'PATCH' : 'POST', here: true,
    body: { ...v, accounts: v.accounts.split(/[\s,;]+/).filter(Boolean), ...(row ? { version: row.version } : {}) },
  }), onDone)
  if (!departments.data) return <ErrorMessage error={departments.error} />
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate}>
      <Field name="label" label={t('accounting.analytic.allocationName')} defaultValue={row?.label} maxLength={100} required />
      <Select name="establishment_id" label={t('accounting.analytic.source')} defaultValue={row?.establishment_id ?? establishmentId ?? ''}>
        {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      <Select name="department_id" label={t('accounting.analytic.sourceDepartment')} defaultValue={row?.department_id ?? ''} required>
        <option value="" />
        {departments.data.filter((d) => d.status === 'actif' || d.id === row?.department_id).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
      </Select>
      <Field name="accounts" label={t('accounting.analytic.accounts')} defaultValue={row?.accounts.join(', ')} />
      <Select name="key_id" label={t('accounting.analytic.key')} defaultValue={row?.key_id ?? ''} required>
        <option value="" />
        {keys.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
      </Select>
    </Form>
  )
}

function Keys({ rows, situation }: { rows: AllocationKey[]; situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState<string | null>(null)
  const may = canHere(MANAGE)
  return (
    <section className="space-y-3">
      <CardTitle action={may && <Button onClick={() => setOpen(open === 'new' ? null : 'new')}>{t('accounting.analytic.addKey')}</Button>}>{t('accounting.analytic.keys')}</CardTitle>
      {rows.length === 0 && <p className="text-sm">{t('accounting.analytic.noKey')}</p>}
      {open === 'new' && <KeyEditor places={situation.places} onDone={() => setOpen(null)} />}
      <ul className="divide-y">
        {rows.map((k) => (
          <li key={k.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p><strong>{k.label}</strong> <Badge>{t(`accounting.analytic.bases.${k.basis}`)}</Badge> {k.status !== 'actif' && <Badge>{t('accounting.journal.archived')}</Badge>}
                <span className="block text-sm text-neutral-600">
                  {k.shares.map((s) => [s.establishment, s.department].filter(Boolean).join(' / ') + (s.value === null ? '' : ` ${Number(s.value).toLocaleString('fr-FR')}${k.basis === 'pourcentage' ? ' %' : ''}`)).join(' · ')}
                </span>
              </p>
              {may && (
                <div className="flex gap-2">
                  {k.status === 'actif' && <Button aria-label={t('accounting.party.editNamed', { name: k.label })} onClick={() => setOpen(open === k.id ? null : k.id)}>{t('accounting.edit')}</Button>}
                  <Toggle path={`accounting/allocation-keys/${k.id}`} row={k} />
                </div>
              )}
            </div>
            {open === k.id && <KeyEditor key={k.version} row={k} places={situation.places} onDone={() => setOpen(null)} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Écritures analytiques : la comptabilité générale ne les voit pas. */
function Entries({ currency }: { currency: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [page, setPage] = useState(1)
  const [undoing, setUndoing] = useState<string | null>(null)
  const found = useHereQuery<AnalyticEntryPage>(`accounting/analytic-entries?page=${page}`)
  const undo = useOrgMutation<unknown, { id: string; reason: string }>(({ id, reason }) => ({ path: `accounting/analytic-entries/${id}/undo`, here: true, body: { reason } }), () => setUndoing(null))
  const data = found.data
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.analytic.entries')}</CardTitle>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data?.results.length === 0 && <p className="text-sm">{t('accounting.analytic.noEntry')}</p>}
      <ul className="divide-y">
        {data?.results.map((e) => (
          <li key={e.id} className="space-y-2 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p>{showDates(e.day)} · <strong>{e.label}</strong> <Badge>{t(`accounting.analytic.kinds.${e.kind}`)}</Badge> {e.undone_at && <Badge tone="warning">{t('accounting.analytic.undone')}</Badge>}
                <span className="block text-sm text-neutral-600">{[e.created_by, e.reason, e.undone_reason].filter(Boolean).join(' · ')}</span>
              </p>
              {!e.undone_at && canHere(MANAGE) && undoing !== e.id && <Button aria-label={t('accounting.analytic.undoNamed', { name: e.label })} onClick={() => { undo.reset(); setUndoing(e.id) }}>{t('accounting.analytic.undo')}</Button>}
            </div>
            <ul className="text-sm">
              {e.lines.map((l, i) => (
                <li key={i} className="flex flex-wrap justify-between gap-x-4">
                  <span>{l.account_number} · {l.establishment} / {l.department} {l.source_entry_id && <Link className="underline" to={`/ecritures/${l.source_entry_id}`}>{l.reference}</Link>}</span>
                  <span className="tabular-nums">{amount(l.amount, currency)}</span>
                </li>
              ))}
            </ul>
            {undoing === e.id && (
              <Form pending={undo.isPending} error={undo.error} submit={t('accounting.analytic.undoConfirm')} onSubmit={(v) => undo.mutate({ id: e.id, reason: v.reason })}>
                <Field name="reason" label={t('accounting.analytic.reason')} maxLength={300} required />
              </Form>
            )}
          </li>
        ))}
      </ul>
      {(page > 1 || data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </section>
  )
}

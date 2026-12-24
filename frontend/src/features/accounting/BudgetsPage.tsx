import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { ApiError } from '@/api/client'
import { Badge, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { monthEnd } from './bank'
import { read } from './draft'
import { BUDGET_TONES, decimalsOf, type Budget, type BudgetList, type Followup, type FollowupRow } from './model'

const VIEWS = ['suivi', 'versions'] as const

/** E168 : budgets par service et par compte, versions et suivi (Comptabilité, 11.5). */
export function BudgetsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const found = useHereQuery<BudgetList | undefined>('accounting/budgets')
  const view = VIEWS.find((v) => v === params.get('view')) ?? 'suivi'
  const change = (values: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [name, value] of Object.entries(values)) next.set(name, value)
    setParams(next, { replace: true })
  }
  const title = t('menu.accounting.budgets')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  const place = data?.places.find((p) => p.id === (params.get('establishment') ?? establishmentId)) ?? data?.places[0]
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}>
      {found.isSuccess && !data && <p>{t('accounting.entry.inactive')}</p>}
      {data && place && (
        <>
          <p className="text-sm text-neutral-600">{t('accounting.budget.help')}</p>
          <div className="flex flex-wrap items-end gap-3">
            {VIEWS.map((v) => <button key={v} type="button" aria-pressed={view === v} className="tab min-h-11" onClick={() => change({ view: v })}>{t(`accounting.budget.views.${v}`)}</button>)}
            {data.places.length > 1 && (
              <Select label={t('accounting.entry.place')} value={place.id} onChange={(e) => change({ establishment: e.target.value })}>
                {data.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </Select>
            )}
          </div>
          {view === 'suivi'
            ? <FollowupView key={place.id} data={data} place={place.id} params={params} change={change} />
            : <Versions key={place.id} data={data} place={place.id} />}
        </>
      )}
    </AdminPage>
  )
}

function Versions({ data, place }: { data: BudgetList; place: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const current = data.years.find((y) => y.starts_on <= data.today && data.today <= y.ends_on) ?? data.years[0]
  const [year, setYear] = useState(current?.id ?? '')
  const [source, setSource] = useState('vide')
  const create = useOrgMutation<Budget, Record<string, string>>((v) => ({
    path: 'accounting/budgets', here: true, body: { year_id: year, establishment_id: place, source, note: v.note, ...(source === 'annee_passee' ? { percent: String(read(v.percent)) } : {}) },
  }), (made) => navigate(`/budgets/${made.id}`))
  const rows = data.budgets.filter((b) => b.establishment_id === place)
  const mine = rows.filter((b) => b.year_id === year)
  const sources = ['vide', 'annee_passee', ...(mine.some((b) => b.status === 'approuve') ? ['approuve'] : [])]
  const nameOf = (id: string) => data.years.find((y) => y.id === id)?.ends_on.slice(0, 4)
  if (!current) return <p>{t('accounting.period.none')}</p>
  return (
    <>
      <section>
        <CardTitle>{t('accounting.budget.views.versions')}</CardTitle>
        {rows.length === 0 && <p>{t('accounting.budget.none')}</p>}
        <ul className="divide-y">
          {rows.map((b) => (
            <li key={b.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <span className="flex flex-wrap items-center gap-2">
                <Link className="font-semibold underline" to={`/budgets/${b.id}`}>{t('accounting.budget.named', { year: nameOf(b.year_id), number: b.number })}</Link>
                <Badge tone={BUDGET_TONES[b.status]}>{t(`accounting.budget.statuses.${b.status}`)}</Badge>
              </span>
              <span className="text-sm text-neutral-600">{b.note}</span>
            </li>
          ))}
        </ul>
      </section>
      {canHere('budget.edit') && (
        <section>
          <CardTitle>{t('accounting.budget.prepare')}</CardTitle>
          <Form pending={create.isPending} error={create.error} submit={t('accounting.budget.create')} onSubmit={create.mutate}>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Select label={t('accounting.budget.year')} value={year} onChange={(e) => { setYear(e.target.value); setSource('vide') }}>
                {data.years.map((y) => <option key={y.id} value={y.id}>{y.ends_on.slice(0, 4)}</option>)}
              </Select>
              <Select label={t('accounting.budget.source')} value={source} onChange={(e) => setSource(e.target.value)}>
                {sources.map((s) => <option key={s} value={s}>{t(`accounting.budget.sources.${s}`)}</option>)}
              </Select>
              {source === 'annee_passee' && <Field name="percent" inputMode="decimal" label={t('accounting.budget.percent')} defaultValue="0" required />}
              <Field name="note" label={t('accounting.budget.note')} maxLength={300} />
            </div>
          </Form>
        </section>
      )}
    </>
  )
}

function FollowupView({ data, place, params, change }: { data: BudgetList; place: string; params: URLSearchParams; change: (values: Record<string, string>) => void }) {
  const { t } = useTranslation()
  const month = data.today.slice(0, 7)
  const start = params.get('start') ?? month
  const end = params.get('end') ?? month
  const found = useHereQuery<Followup>(`accounting/reports/budget?${new URLSearchParams({ establishment: place, start: `${start}-01`, end: monthEnd(end) })}`)
  return (
    <section className="space-y-4">
      <div className="grid max-w-md grid-cols-2 gap-3">
        <Field type="month" label={t('accounting.budget.from')} value={start} onChange={(e) => e.target.value && change({ start: e.target.value, end: e.target.value > end ? e.target.value : end })} />
        <Field type="month" label={t('accounting.budget.to')} value={end} min={start} onChange={(e) => e.target.value && change({ end: e.target.value })} />
      </div>
      {found.isPending && <Loading />}
      {/* Sans budget approuvé, rien ne va mal : on dit seulement quoi faire. */}
      {found.error instanceof ApiError && found.error.code === 'BUDGET_ABSENT' ? <p className="text-sm">{t('accounting.budget.noneApproved')}</p> : <ErrorMessage error={found.error} />}
      {found.data && <FollowupTable data={found.data} />}
    </section>
  )
}

const rate = (value: string | null) => (value === null ? '' : `${Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 1, signDisplay: 'exceptZero' })} %`)

function FollowupTable({ data }: { data: Followup }) {
  const { t } = useTranslation()
  const decimals = decimalsOf(data.totals[0].actual)
  const show = (value: string | null, signed = false) => (value === null ? '' : Number(value).toLocaleString('fr-FR', { minimumFractionDigits: decimals, maximumFractionDigits: decimals, signDisplay: signed ? 'exceptZero' : 'auto' }))
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  const columns = ['actual', 'budget', 'gap', 'percent', ...(data.has_previous ? ['previous', 'previousPercent'] : [])]
  const line = (r: FollowupRow) => (
    <tr key={`${r.department_id}-${r.prefix}`} className="border-t">
      <td className="min-w-48 py-2 pr-3">
        <span className="tabular-nums">{r.prefix}</span> {r.label}
        {r.department && <span className="text-neutral-600"> · {r.department}</span>}
        {!r.planned && <> <Badge tone="info">{t('accounting.budget.unplanned')}</Badge></>}
      </td>
      <td className={cell}>{show(r.actual)}</td>
      <td className={cell}>{show(r.budget)}</td>
      <td className={`${cell} ${r.adverse ? 'font-semibold text-red-800' : ''}`}>{show(r.gap, true)}{r.adverse && <span className="sr-only"> {t('accounting.budget.adverse')}</span>}</td>
      <td className={cell}>{rate(r.percent)}</td>
      {data.has_previous && <td className={`${cell} text-neutral-600`}>{show(r.previous)}</td>}
      {data.has_previous && <td className={`${cell} text-neutral-600`}>{rate(r.previous_percent)}</td>}
    </tr>
  )
  return (
    <>
      <p className="text-sm text-neutral-600">{t('accounting.budget.followupHelp', { number: data.number, currency: data.currency })}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr><th className="py-2 pr-3 text-left">{t('accounting.budget.columns.line')}</th>{columns.map((c) => <th key={c} className="px-2 py-2 text-right">{t(`accounting.budget.columns.${c}`)}</th>)}</tr></thead>
          <tbody>
            {data.rows.map(line)}
            {data.totals.map((total) => (
              <tr key={total.code} className="border-t bg-neutral-50 font-semibold">
                <td className="py-2 pl-2 pr-3">{t(`accounting.budget.totals.${total.code}`)}</td>
                <td className={cell}>{show(total.actual)}</td>
                <td className={cell}>{show(total.budget)}</td>
                <td className={cell}>{show(total.gap, true)}</td>
                <td className={cell}>{rate(total.percent)}</td>
                {data.has_previous && <td className={cell}>{show(total.previous)}</td>}
                {data.has_previous && <td className={cell} />}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

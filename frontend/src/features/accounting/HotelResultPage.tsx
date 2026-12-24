import { Fragment, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { decimalsOf, type HotelResult, type ResultLine, type ResultService } from './model'

const WHOLE = 'societe'

/**
 * E170 : résultat de l'hôtel par service, mois ou période (Comptabilité, 11.2 et 11.3). Un directeur
 * le lit sans droit sur le dossier comptable : l'écran ne demande rien d'autre au serveur.
 */
export function HotelResultPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const place = params.get('establishment') || establishmentId
  const query = new URLSearchParams()
  for (const name of ['start', 'end']) if (params.get(name)) query.set(name, params.get(name)!)
  if (place && place !== WHOLE) query.set('establishment', place)
  const found = useHereQuery<HotelResult | null>(`accounting/reports/hotel?${query}`)
  const data = found.data
  function change(name: string, value: string) {
    if (!value) return
    const next = new URLSearchParams(params)
    next.set(name, value)
    setParams(next, { replace: true })
  }
  if (!establishmentId) return <AdminPage title={t('menu.accounting.hotel')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.accounting.hotel')} subtitle={data?.company}>
      <p className="text-sm text-neutral-600">{t('accounting.hotel.help')}</p>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field type="date" label={t('accounting.from')} value={params.get('start') ?? data?.start ?? ''} onChange={(e) => change('start', e.target.value)} />
        <Field type="date" label={t('accounting.to')} value={params.get('end') ?? data?.end ?? ''} onChange={(e) => change('end', e.target.value)} />
        {data && data.places.length > 1 && (
          <Select label={t('accounting.entry.place')} value={place ?? ''} onChange={(e) => change('establishment', e.target.value)}>
            {data.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            {data.whole && <option value={WHOLE}>{t('accounting.balance.wholeCompany')}</option>}
          </Select>
        )}
      </section>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data === null && <p>{t('accounting.entry.inactive')}</p>}
      {data && <Report data={data} />}
    </AdminPage>
  )
}

function Report({ data }: { data: HotelResult }) {
  const { t } = useTranslation()
  if (data.services.length === 0 && data.below.length === 0) return <><Drafts count={data.drafts} /><p>{t('accounting.hotel.empty')}</p></>
  return (
    <>
      <Drafts count={data.drafts} />
      <Indicators data={data} />
      <ResultTable data={data} />
      <Bridge data={data} />
    </>
  )
}

function Drafts({ count }: { count: number }) {
  const { t } = useTranslation()
  if (count === 0) return null
  return <p className="text-sm"><Badge tone="warning">{t('accounting.balance.provisional')}</Badge> {t('accounting.hotel.drafts', { count })}</p>
}

const percent = (value: string | null) => (value === null ? null : `${(Number(value) * 100).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} %`)

function Indicators({ data }: { data: HotelResult }) {
  const { t } = useTranslation()
  const { indicators, currency, totals, hotels } = data
  const money = (value: string | null) => (value === null ? null : amount(value, currency))
  const shown = ([
    ['gross', money(totals.gross.amount)],
    ['income_per_available', money(indicators.income_per_available)],
    ['gross_per_available', money(indicators.gross_per_available)],
    ['cost_per_occupied', money(indicators.cost_per_occupied)],
    ['staff_share', percent(indicators.staff_share)],
    ['food_cost', percent(indicators.food_cost)],
    ['drink_cost', percent(indicators.drink_cost)],
  ] as const).filter(([, value]) => value !== null)
  return (
    <section className="space-y-4">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 lg:grid-cols-4">
        {shown.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{t(`accounting.hotel.indicators.${name}`)}</dt><dd className="text-lg font-semibold tabular-nums">{value}</dd></div>)}
      </dl>
      {hotels.map((h) => (
        <p key={h.establishment} className="text-sm">
          <strong>{h.establishment}</strong> · {t('accounting.hotel.rooms', { occupied: h.occupied, available: h.available, rate: percent(h.occupancy), adr: amount(h.adr, h.currency), revpar: amount(h.revpar, h.currency) })}
          {h.missing_days > 0 && <> <Badge tone="warning">{t('accounting.hotel.missingDays', { count: h.missing_days })}</Badge></>}
        </p>
      ))}
    </section>
  )
}

function ResultTable({ data }: { data: HotelResult }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState<string | null>(null)
  const { totals } = data
  const decimals = decimalsOf(totals.net.amount)
  const compared = totals.net.previous !== null
  const show = (value: string | null) => (value === null ? '' : Number(value).toLocaleString('fr-FR', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }))
  const planned = totals.net.budget !== null
  const cells = (now: string, before: string | null, budget: string | null) => (
    <>
      <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{show(now)}</td>
      {planned && <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{show(budget)}</td>}
      {planned && <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{budget !== null && show(String(Number(now) - Number(budget)))}</td>}
      {compared && <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums text-neutral-600">{show(before)}</td>}
    </>
  )
  const total = (name: keyof HotelResult['totals']) => (
    <tr className="border-t bg-neutral-50 font-semibold"><td className="py-2 pl-2 pr-3">{t(`accounting.hotel.totals.${name}`)}</td>{cells(totals[name].amount, totals[name].previous, totals[name].budget)}</tr>
  )
  const accounts = (line: ResultLine, key: string) => open === key && line.accounts.map((a) => (
    <tr key={a.account_id} className="text-neutral-600">
      <td className="py-1 pl-8 pr-3">{canHere('accounting_report.view') ? <Link className="tabular-nums underline" to={`/grand-livre/${a.account_id}?${new URLSearchParams({ start: data.start, end: data.end })}`}>{a.number}</Link> : a.number} {a.label}</td>
      {cells(a.amount, null, null)}
    </tr>
  ))
  const line = (row: ResultLine, key: string, label: string, indent: string): ReactNode => (
    <Fragment key={key}>
      <tr>
        <td className={`py-1.5 pr-3 ${indent}`}><button type="button" className="text-left underline decoration-dotted" aria-expanded={open === key} onClick={() => setOpen(open === key ? null : key)}>{label}</button></td>
        {cells(row.amount, row.previous, row.budget)}
      </tr>
      {accounts(row, key)}
    </Fragment>
  )
  const service = (s: ResultService) => (
    <Fragment key={s.id}>
      <tr className="border-t"><td className="py-2 pr-3 font-medium">{s.label}</td>{cells(s.result, s.previous, s.budget)}</tr>
      {s.lines.map((row) => line(row, `${s.id}-${row.code}`, t(`accounting.hotel.natures.${row.code}`), 'pl-4'))}
    </Fragment>
  )
  const of = (section: string) => data.services.filter((s) => s.section === section)
  const unsorted = of('')
  return (
    <section className="space-y-3">
      <CardTitle>{showDates(t('accounting.hotel.title', { start: data.start, end: data.end }))}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              <th className="py-2 pr-3 text-left">{t('accounting.hotel.service')}</th>
              <th className="px-2 py-2 text-right">{t('accounting.hotel.amount', { currency: data.currency })}</th>
              {planned && <th className="px-2 py-2 text-right">{t('accounting.hotel.budget')}</th>}
              {planned && <th className="px-2 py-2 text-right">{t('accounting.hotel.gap')}</th>}
              {compared && <th className="px-2 py-2 text-right">{t('accounting.hotel.previous')}</th>}
            </tr>
          </thead>
          <tbody>
            {of('exploite').map(service)}
            {total('income')}
            {total('operated')}
            {of('non_reparti').map(service)}
            {total('shared')}
            {total('gross')}
            {of('apres_rbe').map(service)}
            {unsorted.length > 0 && <tr className="border-t"><td className="py-2" colSpan={5}><Badge tone="warning">{t('accounting.hotel.unsorted')}</Badge> {canHere('journal.manage') && <Link className="underline" to="/services-comptables">{t('accounting.hotel.sort')}</Link>}</td></tr>}
            {unsorted.map(service)}
            {data.below.map((row) => <Fragment key={row.code}>{line(row, row.code, t(`accounting.hotel.below.${row.code}`), '')}</Fragment>)}
            {total('net')}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** Du résultat comptable à celui de l'écran : ce que l'analytique a déplacé (RG-ANA-01). */
function Bridge({ data }: { data: HotelResult }) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  const { books, moves, net } = data.bridge
  const shown = all ? moves : moves.slice(0, 10)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.hotel.bridge')}</CardTitle>
      <dl className="max-w-xl divide-y text-sm">
        <div className="flex justify-between gap-4 py-2"><dt>{t('accounting.hotel.books')}</dt><dd className="tabular-nums">{amount(books, data.currency)}</dd></div>
        {shown.map((m, i) => <div key={i} className="flex justify-between gap-4 py-2"><dt>{showDates(m.day)} · {m.label}</dt><dd className="whitespace-nowrap tabular-nums">{amount(m.amount, data.currency)}</dd></div>)}
        <div className="flex justify-between gap-4 py-2 font-semibold"><dt>{t('accounting.hotel.totals.net')}</dt><dd className="tabular-nums">{amount(net, data.currency)}</dd></div>
      </dl>
      {moves.length === 0 && <p className="text-sm text-neutral-600">{t('accounting.hotel.noMove')}</p>}
      {moves.length > shown.length && <Button onClick={() => setAll(true)}>{t('accounting.hotel.allMoves', { count: moves.length })}</Button>}
    </section>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Badge, Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'
import { quantity } from './model'

type Report = components['schemas']['StockReport']
type Item = Report['items'][number]
type Values = Pick<Item, 'opening_value' | 'entries_value' | 'consumption_value' | 'losses_value' | 'gaps_value' | 'transfers_value' | 'closing_value'>

const FLOWS = ['entries', 'consumption', 'losses', 'gaps'] as const
const SHOWN = 20
const day = (value: string) => value.split('-').reverse().join('/')

/** Rapports de stock : valeur, consommation, rotation, pertes et écarts (EF-INV-11). */
export function StockReportPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  // Sans dates, le serveur prend du premier du mois à la journée d'exploitation en cours.
  const asked = ['from', 'to', 'warehouse'].flatMap((key) => (params.get(key) ? [[key, params.get(key)!]] : []))
  const query = asked.length ? `?${new URLSearchParams(asked)}` : ''
  const report = useHereQuery<Report>(`inventory/reports${query}`)
  // La liste reste affichée pendant qu'un autre rapport se charge.
  const [known, setKnown] = useState<Report['warehouses']>()
  if (report.data && report.data.warehouses !== known) setKnown(report.data.warehouses)
  const places = report.data?.warehouses ?? known
  const from = params.get('from') ?? report.data?.start ?? ''
  const to = params.get('to') ?? report.data?.end ?? ''
  const change = (values: Record<string, string>) => setParams((old) => {
    const next = new URLSearchParams(old)
    for (const [key, value] of Object.entries(values)) if (value) next.set(key, value); else next.delete(key)
    return next
  }, { replace: true })
  const title = t('menu.inventory.reports')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={title} subtitle={t('inventory.report.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={from} onChange={(e) => e.target.value && change({ from: e.target.value, to: e.target.value > to ? e.target.value : to })} />
        <Field label={t('export.to')} type="date" value={to} onChange={(e) => e.target.value && change({ to: e.target.value, from: e.target.value < from ? e.target.value : from })} />
        <Select label={t('inventory.warehouse')} value={params.get('warehouse') ?? ''} onChange={(e) => change({ warehouse: e.target.value })}>
          <option value="">{t('inventory.report.allWarehouses')}</option>
          {places?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </Select>
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
        <ExportButton path={`inventory/reports/export${query}`} />
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
    </AdminPage>
  )
}

function Blocks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const r = (key: string, options = {}) => t(`inventory.report.${key}`, options)
  const { totals, items } = report
  const money = (value: string | null) => amount(value, report.currency)
  const counted = (value: string, unit: string) => quantity(value, t(`inventory.units.${unit}`))
  // Une sortie est négative dans le rapport ; dans sa propre colonne, elle se lit en positif.
  const out = (value: string) => String(-Number(value) || 0)
  const transfers = !!report.warehouse
  const span = `${r('period', { from: day(report.start), to: day(report.end) })} · ${report.warehouse || r('allWarehouses')}`
  if (items.length === 0) return <><p>{span}</p><p>{r('nothing')}</p></>

  const facts: Cell[][] = [
    [r('openingOn', { date: day(report.start) }), money(totals.opening_value)],
    ...FLOWS.map((name): Cell[] => [r(name), money(totals[`${name}_value`])]),
    ...(transfers ? [[r('transfers'), money(totals.transfers_value)]] : []),
    ...(Number(totals.other_value) ? [[<span key="o">{r('other')}<span className="block text-neutral-600">{r('otherHelp')}</span></span>, money(totals.other_value)]] : []),
    [r('closingOn', { date: day(report.end) }), money(totals.closing_value)],
  ]
  const values = (row: Values): Cell[] => [
    money(row.opening_value), ...FLOWS.map((name) => money(row[`${name}_value`])),
    ...(transfers ? [money(row.transfers_value)] : []), money(row.closing_value),
  ]
  const heads = [r('opening'), ...FLOWS.map((name) => r(name)), ...(transfers ? [r('transfers')] : []), r('closing')]
  const used = items.filter((i) => Number(i.consumption)).sort((a, b) => Number(a.consumption_value) - Number(b.consumption_value))
  const idle = items.filter((i) => i.idle).sort((a, b) => Number(b.closing_value) - Number(a.closing_value))
  const missing = items.filter((i) => Number(i.missing))
  const stocked = items.filter((i) => Number(i.closing)).sort((a, b) => Number(b.closing_value) - Number(a.closing_value))
  const details = (rows: Report['losses']) => rows.map((l): Cell[] => [
    day(l.day), <span key="n">{l.name}<span className="block text-neutral-600">{[l.warehouse, l.reason].filter(Boolean).join(' · ')}</span></span>,
    l.by || t('inventory.automatic'), counted(l.quantity, l.unit), money(l.value),
  ])
  const detailHeads = [r('date'), r('item'), r('by'), r('quantity'), r('value')]
  return (
    <>
      <p>{span}</p>
      {totals.without_cost > 0 && <p>{r('withoutCost', { count: totals.without_cost })}</p>}
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <ReportBlock title={r('summary')} heads={['', '']} figures={1} strong={[0, facts.length - 1]} rows={facts} />
        <LongBlock title={r('consumed')} note={r('rotationHelp')} empty={r('noConsumption')} figures={4} heads={[r('item'), r('quantity'), r('value'), r('rotation'), r('coverage')]}
          rows={used.map((i) => [i.name, counted(out(i.consumption), i.unit), money(out(i.consumption_value)),
            i.rotation === null ? '—' : Number(i.rotation) ? quantity(i.rotation) : r('almostNone'), i.coverage === null ? '—' : r('days', { count: i.coverage })])} />
        <div className="min-w-0 xl:col-span-2">
          <LongBlock title={r('families')} figures={heads.length} heads={[r('family'), ...heads]} rows={report.families.map((f) => [f.name || r('noFamily'), ...values(f)])} />
        </div>
        <LongBlock title={r('stocked', { date: day(report.end) })} empty={r('noStock')} figures={3} heads={[r('item'), r('quantity'), r('averageCost'), r('value')]}
          rows={stocked.map((i) => [<span key="n">{i.name} {Number(i.closing) < 0 && <Badge tone="warning">{t('inventory.negative')}</Badge>}</span>,
            counted(i.closing, i.unit), money(i.average_cost), i.average_cost === null ? '—' : money(i.closing_value)])} />
        <LongBlock title={r('idle')} note={r('idleHelp')} empty={r('noIdle')} figures={2} heads={[r('item'), r('quantity'), r('value')]}
          rows={idle.map((i) => [i.name, counted(i.closing, i.unit), i.average_cost === null ? '—' : money(i.closing_value)])} />
        <LongBlock title={r('losses')} empty={r('noLoss')} figures={2} heads={detailHeads} rows={details(report.losses)} />
        <LongBlock title={r('gaps')} empty={r('noGap')} figures={2} heads={detailHeads} rows={details(report.gaps)} />
        <LongBlock title={r('missing')} note={r('missingHelp')} figures={1} heads={[r('item'), r('quantity')]} rows={missing.map((i) => [i.name, counted(i.missing, i.unit)])} />
      </div>
    </>
  )
}

/** Les premières lignes, puis tout sur demande ; l'impression suit l'écran. */
function LongBlock({ rows, ...rest }: Parameters<typeof ReportBlock>[0]) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  return (
    <ReportBlock {...rest} rows={all ? rows : rows.slice(0, SHOWN)}
      action={rows.length > SHOWN && !all && <Button onClick={() => setAll(true)}>{t('inventory.report.showAll', { count: rows.length })}</Button>} />
  )
}

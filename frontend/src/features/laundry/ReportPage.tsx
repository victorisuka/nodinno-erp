import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, CardTitle, Field } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { count, figure, localTime, type LaundryReport } from './model'
import { LinenPage } from './shared'

/** Produits consommés au kilo, puis entrées, sorties et usure du linge (6.1, 6.5). */
export function LaundryReportPage() {
  const { t } = useTranslation()
  const [today] = useState(() => localTime(new Date().toISOString()).slice(0, 10))
  const [start, setStart] = useState(`${today.slice(0, 8)}01`)
  const [end, setEnd] = useState(today)
  const report = useHereQuery<LaundryReport>(`laundry/report?start=${start}&end=${end}`, !!start && !!end)
  const data = report.data
  return (
    <LinenPage wide title={t('menu.laundry.reports')} subtitle={t('laundry.report.help')} error={report.error}>
      <div className="flex flex-wrap gap-4">
        <Field type="date" label={t('laundry.report.start')} value={start} max={end} onChange={(e) => setStart(e.target.value)} />
        <Field type="date" label={t('laundry.report.end')} value={end} min={start} onChange={(e) => setEnd(e.target.value)} />
      </div>
      {data && <Washing data={data} />}
      {data && <Linen data={data} />}
    </LinenPage>
  )
}

function Washing({ data }: { data: LaundryReport }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-4">
      <CardTitle>{t('laundry.report.products')}</CardTitle>
      {data.programs.length === 0 && <p>{t('laundry.report.noProduct')}</p>}
      {data.programs.map((program) => (
        <div key={program.name} className="space-y-2">
          <p><strong>{program.name}</strong> <span className="text-sm text-neutral-600">{[t('laundry.report.batches', { count: program.batches }), program.weight ? t('laundry.batches.weightOf', { weight: figure(program.weight) }) : t('laundry.report.unweighed'), program.cycles && t('laundry.products.cyclesOf', { count: program.cycles })].filter(Boolean).join(' · ')}</span></p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm tabular-nums">
              <thead><tr>
                <th className="py-2 pr-4">{t('laundry.report.product')}</th>
                {(['planned', 'used', 'gap', 'perKilo', 'cost'] as const).map((k) => <th key={k} className="px-3 py-2 text-right">{t(`laundry.report.${k}`)}</th>)}
              </tr></thead>
              <tbody>
                {program.products.map((row) => {
                  const unit = t(`laundry.units_.${row.unit}`)
                  return (
                    <tr key={`${row.name}-${row.unit}`} className="border-t">
                      <td className="min-w-32 py-2 pr-4 font-semibold">{row.name}</td>
                      <td className="px-3 text-right whitespace-nowrap">{figure(row.planned)} {unit}</td>
                      <td className="px-3 text-right whitespace-nowrap">{figure(row.used)} {unit}</td>
                      <td className="px-3 text-right whitespace-nowrap">{row.gap_percent === null ? '—' : <Badge tone={Number(row.gap_percent) > 0 ? 'warning' : 'neutral'}>{`${Number(row.gap_percent) > 0 ? '+' : ''}${figure(row.gap_percent)} %`}</Badge>}</td>
                      <td className="px-3 text-right whitespace-nowrap">{row.per_kilo === null ? '—' : `${figure(row.per_kilo)} ${unit}`}</td>
                      <td className="px-3 text-right whitespace-nowrap">{row.cost === null ? t('laundry.report.unknown') : amount(row.cost, data.currency)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      {data.without_program > 0 && <p className="text-sm text-neutral-600">{t('laundry.report.without', { count: data.without_program })}</p>}
    </section>
  )
}

function Linen({ data }: { data: LaundryReport }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.linen')}</CardTitle>
      {data.linen.length === 0 ? <p>{t('laundry.report.noLinen')}</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead><tr>
              <th className="py-2 pr-4">{t('laundry.linen')}</th>
              {(['entered', 'left', 'inventory', 'cost', 'washed', 'total', 'worn'] as const).map((k) => <th key={k} className="px-3 py-2 text-right">{t(`laundry.report.${k}`)}</th>)}
            </tr></thead>
            <tbody>
              {data.linen.map((row) => (
                <tr key={row.name} className="border-t">
                  <td className="min-w-32 py-2 pr-4 font-semibold">{row.name}</td>
                  <td className="px-3 text-right whitespace-nowrap">{count(row.entered)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{row.left.length === 0 ? '0' : row.left.map((l) => <span key={l.cause} className="block">{t('laundry.report.cause', { cause: t(`laundry.causes.${l.cause}`), quantity: count(l.quantity) })}</span>)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{row.gap > 0 && '+'}{count(row.gap)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{row.cost === null ? t('laundry.report.unknown') : amount(row.cost, data.currency)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{count(row.washed)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{count(row.total)}</td>
                  <td className="px-3 text-right whitespace-nowrap">{row.worn === null ? '—' : count(row.worn)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-sm text-neutral-600">{t('laundry.report.wornHelp')}</p>
    </section>
  )
}

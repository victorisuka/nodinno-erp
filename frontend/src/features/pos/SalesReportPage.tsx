import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, openPdf } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'
import { cn } from '@/lib/utils'
import { quantity } from './bills'

type Report = components['schemas']['PosReport']
type Index = components['schemas']['ReportIndex']
type Cell = ReactNode

// L'heure du rapport est déjà celle de l'hôtel : on la lit sans la convertir.
const day = (value: string) => value.slice(0, 10).split('-').reverse().join('/')
const moment = (value: string) => `${day(value)} ${value.slice(11, 16)}`

function Documents({ path, query = '' }: { path: string; query?: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [error, setError] = useState<unknown>(null)
  const show = () => {
    setError(null)
    openPdf(`${path}/pdf${query}`, { organisationId, establishmentId }).catch(setError)
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button onClick={show}>{t('pos.report.print')}</Button>
      <ExportButton path={`${path}/export${query}`} />
      <ErrorMessage error={error} />
    </div>
  )
}

/** E107 Rapports de vente : un jour ou une période, un lieu, un service, ou une caisse fermée. */
export function SalesReportPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const index = useHereQuery<Index>('pos/reports')
  const today = index.data?.today ?? ''
  const from = params.get('from') ?? today
  const to = params.get('to') ?? today
  const outlet = index.data?.outlets.find((o) => o.id === params.get('outlet'))
  const service = params.get('service') ?? ''
  const query = `?${new URLSearchParams({ from, to, ...(outlet ? { outlet: outlet.id } : {}), ...(outlet && service ? { service } : {}) })}`
  const report = useHereQuery<Report>(`pos/reports/days${query}`, !!today)
  const change = (values: Record<string, string>) => setParams((old) => {
    const next = new URLSearchParams(old)
    for (const [key, value] of Object.entries(values)) if (value) next.set(key, value); else next.delete(key)
    return next
  }, { replace: true })
  if (!establishmentId) return <AdminPage title={t('menu.pos.reports')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={t('menu.pos.reports')} loading={index.isPending} error={index.error}>
      <div className="flex flex-wrap items-end gap-3">
        <Field label={t('export.from')} type="date" value={from} onChange={(e) => e.target.value && change({ from: e.target.value, ...(e.target.value > to ? { to: e.target.value } : {}) })} />
        <Field label={t('export.to')} type="date" value={to} onChange={(e) => e.target.value && change({ to: e.target.value, ...(e.target.value < from ? { from: e.target.value } : {}) })} />
        <Select label={t('pos.report.outlet')} value={outlet?.id ?? ''} onChange={(e) => change({ outlet: e.target.value, service: '' })}>
          <option value="">{t('pos.report.allOutlets')}</option>
          {index.data?.outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </Select>
        {!!outlet?.services.length && (
          <Select label={t('pos.report.service')} value={service} onChange={(e) => change({ service: e.target.value })}>
            <option value="">{t('pos.report.allServices')}</option>
            {outlet.services.map((name) => <option key={name} value={name}>{name}</option>)}
          </Select>
        )}
        <Documents path="pos/reports/days" query={query} />
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
      <Block title={t('pos.report.sessions')} empty={t('pos.report.noSession')}
        heads={[t('cash.register'), t('pos.report.cashier'), t('pos.report.closedAt'), '']}
        rows={(index.data?.sessions ?? []).map((s) => [
          <Link key={s.id} className="underline" to={`/rapports-de-vente/caisse/${s.id}`}>{s.register}</Link>,
          s.cashier, new Date(s.closed_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' }),
          s.validated ? <Badge tone="good">{t('cash.statuses.validee')}</Badge> : <Badge tone="warning">{t('pos.report.toValidate')}</Badge>,
        ])} />
    </AdminPage>
  )
}

/** Rapport d'une caisse fermée ; celui d'une caisse validée ne change plus. */
export function ShiftReportPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { canHere } = useOrganisation()
  const report = useHereQuery<Report>(`pos/reports/sessions/${id}`)
  const session = report.data?.session
  return (
    <AdminPage wide back={canHere('pos_report.view') ? '/rapports-de-vente' : '/caisse'} title={t('pos.report.shift')} loading={report.isPending} error={report.error}
      subtitle={session && `${session.register} · ${session.cashier} · ${t('pos.report.span', { from: moment(session.opened_at), to: moment(session.closed_at) })}`}>
      {session && (
        <>
          <p>{session.validated_at
            ? <><Badge tone="good">{t('cash.statuses.validee')}</Badge> {t('pos.report.frozen', { name: session.validated_by, date: moment(session.validated_at) })}</>
            : <><Badge tone="warning">{t('pos.report.toValidate')}</Badge> {t('pos.report.moving')}</>}</p>
          <Documents path={`pos/reports/sessions/${id}`} />
          <Blocks report={report.data!} />
        </>
      )}
    </AdminPage>
  )
}

function Block({ title, heads, rows, empty, figures = 0, strong = [] }: {
  title: string
  heads: string[]
  rows: Cell[][]
  /** Sans texte, un bloc vide ne s'affiche pas. */
  empty?: string
  /** Les dernières colonnes, alignées à droite. */
  figures?: number
  strong?: number[]
}) {
  if (rows.length === 0 && !empty) return null
  const right = (i: number) => i >= heads.length - figures && 'text-right tabular-nums'
  return (
    <section className="card min-w-0" aria-label={title}>
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {rows.length === 0 ? <p>{empty}</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            {heads.some(Boolean) && <thead><tr className="text-left text-neutral-600">{heads.map((h, i) => <th key={i} className={cn('px-2 py-1.5 font-medium first:pl-0 last:pr-0', right(i))}>{h}</th>)}</tr></thead>}
            <tbody>
              {rows.map((row, r) => (
                <tr key={r} className={cn('border-t border-neutral-200', strong.includes(r) && 'font-semibold')}>
                  {row.map((cell, i) => <td key={i} className={cn('px-2 py-1.5 align-top first:pl-0 last:pr-0', right(i))}>{cell}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Blocks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const b = (key: string) => t(`pos.report.${key}`)
  return (
    <div className="grid items-start gap-4 xl:grid-cols-2">
      {report.sales.length === 0 && <p className="xl:col-span-2">{b('noSale')}</p>}
      {report.sales.map((sale) => <Sales key={sale.currency} sale={sale} />)}
      <Block title={b('payments')} figures={3} heads={[b('method'), b('count'), b('amount'), b('tipsOver')]}
        rows={report.payments.map((p) => [p.method, p.count, amount(p.amount, p.currency), amount(p.tips, p.currency)])} />
      <Block title={b('tips')} figures={1} heads={[b('server'), b('amount')]} rows={report.tips.map((r) => [r.server, amount(r.amount, r.currency)])} />
      <Block title={b('cash')} figures={4} heads={[t('paymentMethods.currency'), t('cash.floatShort'), t('cash.expected'), t('cash.countedShort'), t('cash.difference')]}
        rows={report.cash.map((c) => [c.currency, ...[c.opening, c.expected, c.counted].map((v) => amount(v, c.currency)),
          <span key="d" className={Number(c.difference) ? 'font-medium text-red-700' : ''}>{amount(c.difference, c.currency)}</span>])} />
      <Block title={b('rooms')} heads={[b('at'), b('room'), b('by'), b('amount')]} figures={1}
        rows={report.rooms.map((r) => [moment(r.at),
          <span key="i">{r.room} · {r.guest} {r.reversed && <Badge>{t('pos.room.reversed')}</Badge>}<span className="block text-neutral-600">{[t('pos.order.number', { number: r.order }), r.reason].filter(Boolean).join(' · ')}</span></span>,
          r.by, amount(r.amount, r.currency)])} />
      <Block title={b('included')} heads={[b('meal'), b('item'), b('quantity'), b('menuValue')]} figures={2}
        rows={report.included.map((r) => [r.meal, r.item, r.quantity, amount(r.value, r.currency)])} />
      <Block title={b('discounts')} heads={[b('at'), b('item'), b('reason'), b('by'), b('amount')]} figures={1}
        rows={report.discounts.map((r) => [moment(r.at),
          <span key="i">{r.item ? `${r.quantity} × ${r.item}` : b('wholeBill')} <Badge tone={r.kind === 'offert' ? 'info' : 'neutral'}>{r.kind === 'offert' ? b('offered') : `${b('discount')}${r.percent ? ` ${r.percent.replace('.', ',')} %` : ''}`}</Badge><span className="block text-neutral-600">{t('pos.order.number', { number: r.order })}</span></span>,
          r.reason, r.approved_by ? t('pos.report.agreed', { by: r.by, name: r.approved_by }) : r.by, amount(r.amount, r.currency)])} />
      <Block title={b('unpaid')} heads={[b('order'), b('customer'), b('reason'), b('by'), b('left')]} figures={1}
        rows={report.unpaid.map((r) => [r.order, [r.invoice, r.customer].filter(Boolean).join(' · '), r.reason, r.by, amount(r.amount, r.currency)])} />
      <Block title={b('cancellations')} heads={[b('at'), b('item'), b('reason'), b('by'), b('amount')]} figures={1}
        rows={report.cancellations.map((r) => [moment(r.at),
          <span key="i">{r.quantity} × {r.item} {r.prepared && <Badge tone="warning">{b('prepared')}</Badge>}<span className="block text-neutral-600">{t('pos.order.number', { number: r.order })}</span></span>,
          r.reason, r.approved_by ? t('pos.report.agreed', { by: r.by, name: r.approved_by }) : r.by, amount(r.amount, r.currency)])} />
      <Block title={b('refunds')} heads={[b('at'), b('invoice'), b('reason'), b('by'), b('amount')]} figures={1}
        rows={report.refunds.map((r) => [moment(r.at), <span key="i">{r.invoice}<span className="block text-neutral-600">{r.credit_note}</span></span>, r.reason, r.by, amount(r.amount, r.currency)])} />
    </div>
  )
}

function Sales({ sale }: { sale: Report['sales'][number] }) {
  const { t } = useTranslation()
  const b = (key: string) => t(`pos.report.${key}`)
  const money = (value: string | null | undefined) => amount(value, sale.currency)
  const less = ([['refunded', sale.refunded], ['roomReversed', sale.room_reversed]] as const).filter(([, value]) => Number(value) > 0)
  const facts: Cell[][] = [
    [b('bills'), sale.bills], [b('orders'), sale.orders], [b('covers'), sale.covers], [b('averageOrder'), money(sale.average)],
    [b('totalHt'), money(sale.total_ht)], ...sale.taxes.map((tax): Cell[] => [tax.name, money(tax.amount)]),
    [b('total'), money(sale.total)],
    ...less.map(([name, value]): Cell[] => [b(name), money(`-${value}`)]), ...(less.length ? [[b('net'), money(sale.net)]] : []),
  ]
  const sold = (rows: typeof sale.families) => rows.map((r): Cell[] => [r.name, quantity(r.quantity), money(r.total_ht), money(r.total)])
  const columns = [b('quantity'), b('ht'), b('total')]
  return (
    <>
      <Block title={t('pos.report.sales', { currency: sale.currency })} heads={['', '']} figures={1} rows={facts}
        strong={[5 + sale.taxes.length, ...(less.length ? [facts.length - 1] : [])]} />
      <Block title={`${b('servers')} (${sale.currency})`} figures={4} heads={[b('server'), b('orders'), b('covers'), b('total'), b('average')]}
        rows={sale.servers.map((s) => [s.name, s.orders, s.covers, money(s.total), money(s.average)])} />
      <Block title={`${b('families')} (${sale.currency})`} figures={3} heads={[b('family'), ...columns]} rows={sold(sale.families)} />
      <Block title={`${b('items')} (${sale.currency})`} figures={3} heads={[b('item'), ...columns]} rows={sold(sale.items)} />
    </>
  )
}

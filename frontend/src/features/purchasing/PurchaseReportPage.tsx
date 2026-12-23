import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Button, ErrorMessage, Field, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { quantity } from '@/features/inventory/model'
import { amount } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'
import { showDates } from '@/lib/dates'
import { figure, percent, type Report } from './model'

const SHOWN = 20

/** E145 : achats, commandes ouvertes, écarts, prix, fournisseurs et approbations (Achats, 10.3). */
export function PurchaseReportPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  // Sans dates, le serveur prend du premier du mois à la journée d'exploitation en cours.
  const asked = ['from', 'to'].flatMap((key) => (params.get(key) ? [[key, params.get(key)!]] : []))
  const query = asked.length ? `?${new URLSearchParams(asked)}` : ''
  const report = useHereQuery<Report>(`purchasing/reports${query}`)
  const from = params.get('from') ?? report.data?.start ?? ''
  const to = params.get('to') ?? report.data?.end ?? ''
  const change = (start: string, end: string) => start && end && setParams({ from: start, to: end }, { replace: true })
  const title = t('menu.purchasing.reports')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={title} subtitle={t('purchasing.report.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={from} onChange={(e) => change(e.target.value, e.target.value > to ? e.target.value : to)} />
        <Field label={t('export.to')} type="date" value={to} onChange={(e) => change(e.target.value < from ? e.target.value : from, e.target.value)} />
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
        <ExportButton path={`purchasing/reports/export${query}`} />
        <LinkButton to="/historique-prix">{t('purchasing.history.title')}</LinkButton>
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
    </AdminPage>
  )
}

function Blocks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const r = (key: string, options = {}) => t(`purchasing.report.${key}`, options)
  const { purchases, approvals } = report
  const money = (value: string) => amount(value, report.currency)
  // L'unité écrite sur une commande est un texte libre ; celle du stock se traduit.
  const counted = (value: string, unit: string) => quantity(value, t(`inventory.units.${unit}`, { defaultValue: unit }))
  const order = (id: string, number: string) => (canHere('purchase_order.view') ? <Link className="underline" to={`/commandes-achat/${id}`}>{number}</Link> : number)
  const small = (main: React.ReactNode, ...more: (string | null | false)[]) => <>{main}<span className="block text-neutral-600">{more.filter(Boolean).join(' · ')}</span></>
  const groups = (rows: Report['purchases']['suppliers'], empty: string) => rows.map((g): Cell[] => [g.name || empty, money(g.value), percent(g.share)])
  const invoice = (id: string, number: string) => (canHere('supplier_invoice.view') ? <Link className="underline" to={`/factures-fournisseurs/${id}`}>{number}</Link> : number)
  const uninvoiced = report.not_invoiced.reduce((sum, line) => sum + Number(line.value), 0)
  const openTotal = report.open.reduce((sum, line) => sum + Number(line.value), 0)
  const rate = (value: string | null) => (value === null ? '—' : percent(value))
  return (
    <>
      <p>{r('period', { from: showDates(report.start), to: showDates(report.end) })} · <strong>{r('total', { value: money(purchases.total) })}</strong></p>
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <Block title={r('suppliers')} note={r('valueHelp')} empty={r('noPurchase')} figures={2} heads={[r('supplier'), r('value'), r('share')]} rows={groups(purchases.suppliers, '')} />
        <Block title={r('families')} figures={2} heads={[r('family'), r('value'), r('share')]} rows={groups(purchases.families, r('noFamily'))} />
        <Block title={r('departments')} figures={2} heads={[r('department'), r('value'), r('share')]} rows={groups(purchases.departments, r('noDepartment'))} />
        <Block title={r('items')} figures={2} heads={[r('item'), r('quantity'), r('value')]} rows={purchases.items.map((i) => [i.name, counted(i.quantity, i.unit), money(i.value)])} />
        <Block title={r('open', { date: showDates(report.day) })} note={r('openHelp', { value: money(String(openTotal)) })} empty={r('noOpen')} figures={2} heads={[r('order'), r('item'), r('left'), r('value')]}
          rows={report.open.map((l) => [small(order(l.order_id, l.number), l.supplier, l.due && showDates(l.due)), l.label, counted(l.quantity, l.unit), money(l.value)])} />
        <Block title={r('gaps')} empty={r('noGap')} figures={2} heads={[r('date'), r('item'), r('gap'), r('quantity'), r('value')]}
          rows={report.gaps.map((g) => [showDates(g.day), small(g.label, g.supplier), small(r(`kinds.${g.kind}`), g.reason ? t(`purchasing.receipts.refusals.${g.reason}`) : g.note), counted(g.quantity, g.unit), money(g.value)])} />
        <Block title={r('notInvoiced', { date: showDates(report.end < report.day ? report.end : report.day) })} note={r('notInvoicedHelp', { value: money(String(uninvoiced)) })} empty={r('noNotInvoiced')} figures={2} heads={[r('receipt'), r('item'), r('quantity'), r('value')]}
          rows={report.not_invoiced.map((l) => [small(canHere('goods_receipt.view') ? <Link className="underline" to={`/receptions/${l.receipt_id}`}>{l.number}</Link> : l.number, l.supplier, showDates(l.day)), small(l.label, l.checking && r('checking')), counted(l.quantity, l.unit), money(l.value)])} />
        <Block title={r('variances')} empty={r('noVariance')} figures={1} heads={[r('invoice'), r('item'), r('outcome'), r('gap')]}
          rows={report.variances.map((v) => [small(invoice(v.invoice_id, v.number), v.supplier, showDates(v.day)), v.label, small(r(`outcomes.${v.outcome}`), v.accepted_by, v.reason), small(amount(v.amount, v.currency), r(`gapKinds.${v.kind}`))])} />
        <Block title={r('schedule')} empty={r('noSchedule')} figures={1} heads={[r('due'), r('invoice'), r('toPay')]}
          note={[r('scheduleHelp'), ...report.schedule.totals.map((s) => [r('totalDue', { value: amount(s.amount, s.currency) }), Number(s.late) > 0 && r('totalLate', { value: amount(s.late, s.currency) })].filter(Boolean).join(', '))].join(' · ')}
          rows={report.schedule.rows.map((s) => [small(showDates(s.due_on), s.days > 0 && r('late', { count: s.days })), small(invoice(s.invoice_id, s.number), s.supplier), amount(s.amount, s.currency)])} />
        <Block title={r('credits')} note={r('creditsHelp')} empty={t('purchasing.credits.noExpected')} figures={1} heads={[r('supplier'), r('invoice'), r('left')]}
          rows={report.credits.map((c) => [small(c.supplier, t('purchasing.credits.since', { count: c.days })), small(invoice(c.invoice_id, c.invoice_number), c.return_number ? t('purchasing.credits.forReturn', { number: c.return_number }) : t('purchasing.credits.kinds.ecart')), amount(c.left ?? '0', c.currency)])} />
        <Block title={r('prices')} note={r('pricesHelp', { currency: report.currency })} empty={r('noChange')} figures={3} heads={[r('item'), r('before'), r('last'), r('change')]}
          rows={report.prices.map((p) => [
            <Link key="n" className="underline" to={`/historique-prix?item=${p.item_id}`}>{p.name}</Link>, figure(p.from_price), `${figure(p.to_price)} / ${t(`inventory.units.${p.unit}`)}`,
            p.change === null ? '—' : `${Number(p.change) > 0 ? '+' : ''}${percent(p.change)}`,
          ])} />
        <Block title={r('performance')} note={r('performanceHelp')} empty={r('noDelivery')} figures={4} heads={[r('supplier'), r('deliveries'), r('punctuality'), r('conformity'), r('credits')]}
          rows={report.suppliers.map((s) => [s.name, s.deliveries, small(rate(s.punctuality), s.due > 0 && r('onTime', { count: s.on_time, total: s.due })), rate(s.conformity), s.credits === 0 ? '—' : small(s.credits, s.credit_days !== null && t('purchasing.credits.since', { count: s.credit_days }))])} />
        <div className="min-w-0 xl:col-span-2">
          <Block title={r('approvals')} empty={r('noApproval')} figures={1} heads={[r('order'), r('askedBy'), r('answer'), r('delay'), r('amount')]}
            note={[
              r('asked', { count: approvals.asked }), r('refused', { count: approvals.refused + approvals.returned }), r('delegated', { count: approvals.delegated }), r('split', { count: approvals.split }),
              approvals.average_hours !== null && r('average', { hours: quantity(approvals.average_hours) }),
            ].filter(Boolean).join(' · ')}
            rows={approvals.rows.map((a) => [
              small(order(a.order_id, a.number), a.title, a.split && r('splitOne')), small(a.asked_by, showDates(a.asked_at.slice(0, 10))),
              small(r(`answers.${a.status}`), a.answered_by.join(', '), a.delegated && r('delegatedOne'), a.comment), a.hours === null ? '—' : r('hours', { hours: quantity(a.hours) }), amount(a.amount, a.currency),
            ])} />
        </div>
      </div>
    </>
  )
}

/** Les premières lignes, puis tout sur demande ; l'impression suit l'écran. */
function Block({ rows, ...rest }: Parameters<typeof ReportBlock>[0]) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  return (
    <ReportBlock {...rest} rows={all ? rows : rows.slice(0, SHOWN)}
      action={rows.length > SHOWN && !all && <Button onClick={() => setAll(true)}>{t('inventory.report.showAll', { count: rows.length })}</Button>} />
  )
}

import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { quantity } from '@/features/inventory/model'
import { amount, download, imageUrl } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { InvoiceEditor } from './InvoiceEditor'
import { INVOICE_TONES, NOTE_TONES, PAYMENT_METHODS, creditPath, figure, percent, useInvoiceSetup, type Invoice, type InvoiceLine } from './model'

type Credits = Record<string, string[]>
const LIST = '/factures-fournisseurs'

export function NewInvoicePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const setup = useInvoiceSetup()
  return (
    <AdminPage title={t('purchasing.invoices.new')} back={LIST} loading={!!establishmentId && setup.isPending} error={setup.error}>
      {!establishmentId ? <p>{t('context.chooseEstablishment')}</p> : setup.data && <InvoiceEditor setup={setup.data} />}
    </AdminPage>
  )
}

/** E143 : le document d'un côté, la comparaison ligne par ligne de l'autre. */
export function InvoicePage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const found = useHereQuery<Invoice>(`purchasing/invoices/${id}`)
  const setup = useInvoiceSetup(editing)
  const refusal = (useLocation().state as { refusal?: string } | null)?.refusal
  const title = t('menu.purchasing.invoices')
  const invoice = found.data
  if (!establishmentId) return <AdminPage title={title} back={LIST}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={invoice?.supplier_number ?? title} back={LIST} loading={found.isPending || (editing && setup.isPending)} error={found.error ?? setup.error}
      subtitle={invoice && <>{canHere('supplier.view') ? <Link className="underline" to={`/fournisseurs/${invoice.supplier_id}`}>{invoice.supplier_name}</Link> : invoice.supplier_name} · <Badge tone={INVOICE_TONES[invoice.status]}>{t(`purchasing.invoices.statuses.${invoice.status}`)}</Badge>{invoice.overdue && <> <Badge tone="critical">{t('purchasing.invoices.overdue')}</Badge></>}</>}>
      {invoice && (editing && setup.data
        ? <InvoiceEditor setup={setup.data} invoice={invoice} onDone={() => setEditing(false)} />
        : (
          <>
            {refusal && !invoice.matched && <p role="alert" className="rounded border border-red-300 bg-red-50 p-3">{refusal}</p>}
            <Facts invoice={invoice} />
            <div className="grid items-start gap-6 xl:grid-cols-2">
              {/* Sur un écran étroit, la comparaison passe avant le document. */}
              <div className="order-last min-w-0 xl:order-none"><Document invoice={invoice} /></div>
              <div className="min-w-0 space-y-6">
                <Matching key={invoice.version} invoice={invoice} onEdit={() => setEditing(true)} />
                {settled(invoice) && <Credits invoice={invoice} />}
              </div>
            </div>
          </>
        ))}
    </AdminPage>
  )
}

/** Contrôlée : elle peut recevoir des avoirs. */
const settled = (invoice: Invoice) => invoice.status === 'bonne_a_payer' || invoice.status === 'payee'

/** Avoirs attendus et reçus sur cette facture (9.2). */
function Credits({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const money = (value: string) => amount(value, invoice.currency)
  const creates = canHere('supplier_invoice.create')
  return (
    <section className="space-y-3">
      <CardTitle action={creates && <LinkButton to={creditPath({ invoice_id: invoice.id })}>{t('purchasing.credits.enter')}</LinkButton>}>{t('purchasing.credits.ofInvoice')}</CardTitle>
      {invoice.expected_credits.length === 0 && invoice.credit_notes.length === 0 && <p>{t('purchasing.credits.noneHere')}</p>}
      {invoice.expected_credits.length > 0 && (
        <ul className="divide-y">
          {invoice.expected_credits.map((e) => {
            const name = e.return_number ? t('purchasing.credits.forReturn', { number: e.return_number }) : t(`purchasing.credits.kinds.${e.kind}`)
            return (
              <li key={`${e.kind}${e.return_id}`} className="py-2">
                {e.return_id && canHere('supplier_return.view') ? <Link className="underline" to={`/retours-fournisseurs/${e.return_id}`}>{name}</Link> : name}
                <span className="block text-sm text-neutral-600">{Number(e.left) > 0 ? t('purchasing.credits.leftOf', { left: money(e.left), total: money(e.amount) }) : t('purchasing.credits.complete', { total: money(e.amount) })}</span>
              </li>
            )
          })}
        </ul>
      )}
      {invoice.credit_notes.length > 0 && (
        <ul aria-label={t('purchasing.credits.notes')} className="divide-y">
          {invoice.credit_notes.map((n) => (
            <li key={n.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span className="flex flex-wrap items-center gap-2"><Link className="underline" to={`/retours-fournisseurs/avoirs/${n.id}`}>{t('purchasing.credits.named', { number: n.supplier_number })}</Link> · {showDates(n.credited_on)} <Badge tone={NOTE_TONES[n.status]}>{t(`purchasing.credits.statuses.${n.status}`)}</Badge></span>
              <span className="tabular-nums">{money(n.total)}</span>
            </li>
          ))}
        </ul>
      )}
      {Number(invoice.refund) > 0 && <p role="status">{t('purchasing.credits.refund', { value: money(invoice.refund), name: invoice.supplier_name })}</p>}
    </section>
  )
}

function Facts({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const i = (key: string) => t(`purchasing.invoices.${key}`)
  const money = (value: string) => amount(value, invoice.currency)
  const rows = [
    [i('totalLabel'), money(invoice.total)],
    [i('taxLabel'), Number(invoice.total_tax) > 0 && money(invoice.total_tax)],
    [t('purchasing.credits.credited'), Number(invoice.credited) > 0 && money(invoice.credited)],
    [i('disputed'), Number(invoice.awaited) > 0 && money(invoice.awaited)],
    [i(invoice.status === 'payee' ? 'paidAmount' : 'toPay'), settled(invoice) && invoice.payable !== invoice.total && money(invoice.payable)],
    [i('date'), showDates(invoice.invoiced_on)],
    [i('due'), showDates(invoice.due_on)],
    [i('rate'), invoice.exchange_rate && invoice.base_currency !== invoice.currency && `1 ${invoice.currency} = ${figure(invoice.exchange_rate)} ${invoice.base_currency}`],
    [i('enteredBy'), invoice.entered_by],
    [i('approvedBy'), invoice.approved_at && (invoice.approved_by || i('unattended'))],
    [i('varianceBy'), invoice.variance_by && `${invoice.variance_by} : ${invoice.variance_reason}`],
    [i('rejectedBy'), invoice.rejected_by && `${invoice.rejected_by} : ${invoice.rejection_reason}`],
    [i('paidOn'), invoice.paid_on && [showDates(invoice.paid_on), i(`methods.${invoice.payment_method}`), invoice.payment_reference].filter(Boolean).join(' · ')],
    [i('note'), invoice.note],
  ].filter(([, value]) => value)
  return <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2 xl:grid-cols-4">{rows.map(([name, value]) => <div key={String(name)}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}</dl>
}

function Document({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const context = { organisationId, establishmentId }
  const path = `purchasing/invoices/${invoice.id}/file`
  const [error, setError] = useState<unknown>(null)
  const shown = useQuery({
    queryKey: ['org', organisationId, path, invoice.version],
    queryFn: () => imageUrl(path, context),
    enabled: !!invoice.file_type,
    gcTime: 0,
  })
  const url = shown.data
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  if (!invoice.file_type) return <p>{t('purchasing.invoices.noDocument')}</p>
  const name = t('purchasing.invoices.documentOf', { number: invoice.supplier_number })
  return (
    <section className="space-y-3">
      <CardTitle action={<Button onClick={() => { setError(null); download(path, context).catch(setError) }}>{t('purchasing.download')}</Button>}>{t('purchasing.invoices.documentTitle')}</CardTitle>
      <ErrorMessage error={shown.error ?? error} />
      {url && (invoice.file_type === 'application/pdf'
        ? <iframe title={name} src={url} className="hidden h-[70vh] w-full rounded border sm:block" />
        : <img alt={name} src={url} className="max-h-[70vh] max-w-full rounded border object-contain" />)}
    </section>
  )
}

function Matching({ invoice, onEdit }: { invoice: Invoice; onEdit: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [credits, setCredits] = useState<Credits>(() => Object.fromEntries(invoice.lines.map((l) => [l.id, l.gaps.filter((g) => g.credit).map((g) => g.kind)])))
  const [form, setForm] = useState<'accept' | 'reject' | 'pay' | 'unpay' | null>(null)
  const path = `purchasing/invoices/${invoice.id}`
  const act = useOrgMutation<Invoice, { name: string; body?: Record<string, unknown> }>(({ name, body }) => ({ path: `${path}/${name}`, here: true, body: { version: invoice.version, ...body } }))
  const erase = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate(LIST))
  const open = invoice.status === 'saisie' || invoice.status === 'en_ecart'
  const [creates, approves] = [canHere('supplier_invoice.create'), canHere('supplier_invoice.approve')]
  const accepts = canHere('supplier_invoice.accept_variance') && invoice.can_accept
  const chosen = { credits: Object.entries(credits).map(([line_id, kinds]) => ({ line_id, kinds })) }
  // Écarts hors tolérance pour lesquels aucun avoir n'est coché.
  const left = invoice.lines.flatMap((l) => l.gaps.filter((g) => g.over && !credits[l.id]?.includes(g.kind)))
  const mustCredit = left.some((g) => g.kind === 'quantite' || g.kind === 'sans_commande')
  const waiting = invoice.lines.reduce((sum, l) => sum + l.gaps.filter((g) => credits[l.id]?.includes(g.kind)).reduce((all, g) => all + Number(g.gross), 0), 0)
  const toggle = (line: string, kind: string) => { act.reset(); setCredits({ ...credits, [line]: credits[line].includes(kind) ? credits[line].filter((k) => k !== kind) : [...credits[line], kind] }) }
  const show = (name: typeof form) => { act.reset(); setForm(form === name ? null : name) }
  const busy = act.isPending || erase.isPending
  const matched = open && invoice.matched
  return (
    <section className="min-w-0 space-y-4">
      <CardTitle>{t('purchasing.invoices.comparison')}</CardTitle>
      {open && !invoice.matched && <p>{t('purchasing.invoices.matchHelp')}</p>}
      {open && invoice.invoices_blocked && <p role="status" className="rounded border border-amber-400 bg-amber-50 p-3">{t('purchasing.invoices.supplierBlocked', { name: invoice.supplier_name })}</p>}
      {matched && invoice.lines.every((l) => l.gaps.length === 0) && <p>{t('purchasing.invoices.conform')}</p>}
      {open && !invoice.written.balanced && <p role="status" className="rounded border border-amber-400 bg-amber-50 p-3">{t('purchasing.invoices.unbalanced', { lines: amount(invoice.written.total, invoice.currency), document: amount(invoice.total, invoice.currency), tax: amount(invoice.written.total_tax, invoice.currency) })}</p>}
      <ul className="divide-y">
        {invoice.lines.map((l) => <Line key={l.id} invoice={invoice} line={l} credits={credits[l.id] ?? []} onCredit={matched && (approves || creates || accepts) ? (kind) => toggle(l.id, kind) : undefined} />)}
      </ul>
      {matched && waiting > 0 && <p>{t('purchasing.invoices.willPay', { credit: amount(waiting, invoice.currency), value: amount(Number(invoice.total) - waiting, invoice.currency) })}</p>}
      {matched && mustCredit && <p className="text-sm text-neutral-600">{t('purchasing.invoices.mustCredit')}</p>}
      {matched && invoice.asked && left.length > 0 && <p role="status">{t('purchasing.invoices.waitingAnswer')}</p>}
      <div className="flex flex-wrap gap-2">
        {matched && approves && left.length === 0 && <Button variant="primary" disabled={busy} onClick={() => act.mutate({ name: 'approve', body: chosen })}>{t('purchasing.invoices.approve')}</Button>}
        {matched && accepts && left.length > 0 && !mustCredit && <Button variant="primary" aria-expanded={form === 'accept'} onClick={() => show('accept')}>{t('purchasing.invoices.accept')}</Button>}
        {matched && creates && !accepts && left.length > 0 && !mustCredit && <Button variant="primary" disabled={busy} onClick={() => act.mutate({ name: 'ask', body: chosen })}>{t(invoice.asked ? 'purchasing.invoices.askAgain' : 'purchasing.invoices.ask')}</Button>}
        {open && creates && <Button variant={invoice.matched ? 'secondary' : 'primary'} disabled={busy} onClick={() => act.mutate({ name: 'match' })}>{t(invoice.matched ? 'purchasing.invoices.matchAgain' : 'purchasing.invoices.match')}</Button>}
        {open && creates && <Button disabled={busy} onClick={onEdit}>{t('purchasing.edit')}</Button>}
        {open && approves && <Button aria-expanded={form === 'reject'} onClick={() => show('reject')}>{t('purchasing.invoices.reject')}</Button>}
        {open && creates && !invoice.matched && <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.invoices.confirmDelete')) && erase.mutate(undefined)}>{t('purchasing.invoices.delete')}</Button>}
        {invoice.status === 'bonne_a_payer' && approves && Number(invoice.payable) > 0 && <Button variant="primary" aria-expanded={form === 'pay'} onClick={() => show('pay')}>{t('purchasing.invoices.pay')}</Button>}
        {invoice.status === 'payee' && approves && <Button aria-expanded={form === 'unpay'} onClick={() => show('unpay')}>{t('purchasing.invoices.unpay')}</Button>}
      </div>
      <ErrorMessage error={erase.error ?? (form ? null : act.error)} />
      {form === 'pay' && (
        <Form pending={busy} error={act.error} submit={t('purchasing.invoices.pay')} onSubmit={(values) => act.mutate({ name: 'record-payment', body: values })}>
          <p className="text-sm text-neutral-600">{t('purchasing.invoices.payHelp')}</p>
          <Field name="paid_on" type="date" label={t('purchasing.invoices.paidOn')} required />
          <Select name="method" label={t('purchasing.invoices.method')} required>
            {PAYMENT_METHODS.map((m) => <option key={m} value={m}>{t(`purchasing.invoices.methods.${m}`)}</option>)}
          </Select>
          <Field name="reference" label={t('purchasing.invoices.reference')} maxLength={100} />
        </Form>
      )}
      {form && form !== 'pay' && (
        <Form key={form} pending={busy} error={act.error} submit={t(`purchasing.invoices.${form}`)}
          onSubmit={({ reason }) => act.mutate({ name: { accept: 'accept-variance', reject: 'reject', unpay: 'cancel-payment' }[form], body: { reason, ...(form === 'accept' && chosen) } })}>
          <Field name="reason" label={t(`purchasing.invoices.reasons.${form}`)} maxLength={300} required autoFocus />
        </Form>
      )}
    </section>
  )
}

/** Une ligne facturée, face à la commande et à ce qui est reçu (8.2). */
function Line({ invoice, line, credits, onCredit }: { invoice: Invoice; line: InvoiceLine; credits: string[]; onCredit?: (kind: string) => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const unit = line.unit || (line.stock_unit ? t(`inventory.units.${line.stock_unit}`) : '')
  const compared = line.order_id && line.expected_quantity !== null && line.expected_price !== null
  const taxed = Number(line.tax_rate) > 0 || Number(line.expected_tax_rate ?? 0) > 0
  const money = (value: string) => `${figure(value)} ${invoice.currency}`
  const rows: [string, string, string | null][] = line.fee_kind
    ? [['amount', money(line.unit_price), line.expected_price && money(line.expected_price)]]
    : [['quantity', quantity(line.quantity, unit), line.expected_quantity && quantity(line.expected_quantity, unit)], ['price', money(line.unit_price), line.expected_price && money(line.expected_price)]]
  if (taxed) rows.push(['tax', percent(line.tax_rate), line.expected_tax_rate && percent(line.expected_tax_rate)])
  return (
    <li className="space-y-2 py-4">
      <p className="flex flex-wrap items-center justify-between gap-2">
        <span><strong>{line.label}</strong> <span className="text-sm text-neutral-600">· {line.order_id
          ? canHere('purchase_order.view') ? <Link className="underline" to={`/commandes-achat/${line.order_id}`}>{line.order_number}</Link> : line.order_number
          : t('purchasing.invoices.withoutOrder')}</span></span>
        <span className="tabular-nums">{amount(line.total_ht, invoice.currency)}</span>
      </p>
      <table className="w-full table-fixed text-sm">
        <thead><tr><td /><th scope="col" className="text-right">{t('purchasing.invoices.billed')}</th>{compared && <th scope="col" className="text-right">{t('purchasing.invoices.expected')}</th>}</tr></thead>
        <tbody>
          {rows.map(([name, billed, expected]) => (
            <tr key={name}><th scope="row" className="text-left font-normal text-neutral-600">{t(`purchasing.invoices.compare.${name}`)}</th><td className="text-right tabular-nums">{billed}</td>{compared && <td className="text-right tabular-nums">{expected}</td>}</tr>
          ))}
        </tbody>
      </table>
      {line.gaps.map((g) => (
        <div key={g.kind} className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <Badge tone={g.over ? 'warning' : 'neutral'}>{t(`purchasing.invoices.gaps.${g.kind}`, { value: amount(g.net, invoice.currency) })}</Badge>
          {!g.over && <span className="text-sm text-neutral-600">{t(Number(g.net) < 0 ? 'purchasing.invoices.inFavour' : 'purchasing.invoices.tolerated')}</span>}
          {onCredit
            ? Number(g.gross) > 0 && <label className="flex gap-2 text-sm"><input type="checkbox" checked={credits.includes(g.kind)} onChange={() => onCredit(g.kind)} /> {t('purchasing.invoices.askCredit', { value: amount(g.gross, invoice.currency) })}</label>
            : g.credit && <span className="text-sm">{t('purchasing.invoices.creditExpected', { value: amount(g.gross, invoice.currency) })}</span>}
        </div>
      ))}
    </li>
  )
}

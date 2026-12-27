import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { DepositList } from './DepositsCard'
import { STATUS_TONES, type Account, type AccountLine } from './model'
import { decimal, type Offers } from './quote'
import { SalesFamily } from './QuoteEditor'
import { ReturnFields } from './ReturnFields'

type Act = { path: string; method?: string; body?: Record<string, unknown> }
const useAct = (id: string, onDone?: () => void) => useOrgMutation<Account, Act>(({ path, method, body }) => ({ path: `events/bookings/${id}${path}`, here: true, method, body }), onDone)

/** E207 : prévu, réel, acomptes et reste ; puis la facture finale (10.5). */
export function AccountPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Account | null>(`events/bookings/${id}/account`)
  if (!establishmentId) return <AdminPage title={t('banquets.account.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  const open = data?.status === 'confirme' || data?.status === 'en_cours' || data?.status === 'termine'
  return (
    <AdminPage title={data ? t('banquets.account.named', { title: data.title }) : t('banquets.account.title')} back={`/banquets/dossiers/${id}`} loading={found.isPending} error={found.error}>
      {data === null && <p>{t('banquets.account.none')}</p>}
      {data && (
        <>
          <section className="space-y-1">
            <p className="flex flex-wrap items-center gap-2"><span>{data.number}</span> <Badge tone={STATUS_TONES[data.status]}>{t(`banquets.statuses.${data.status}`)}</Badge></p>
            {data.guaranteed !== null && <p>{t('banquets.account.guests', { guaranteed: data.guaranteed, billed: data.guests })}{data.present !== null && ` ${t('banquets.account.present', { count: data.present })}`}</p>}
          </section>
          <Lines id={id} data={data} open={open} />
          {open && <SupplementCard id={id} data={data} />}
          <section>
            <CardTitle>{t('banquets.account.money')}</CardTitle>
            <dl className="max-w-md space-y-1">
              <Row name={t('banquets.quote.totalHt')} value={amount(data.total_ht, data.currency)} />
              {data.taxes.map((tax) => <Row key={tax.name} name={tax.name} value={amount(tax.amount, data.currency)} />)}
              <Row strong name={t('banquets.quote.total')} value={amount(data.total, data.currency)} />
              <Row name={t('banquets.account.quoted')} value={amount(data.quote_total, data.currency)} />
              <Row name={t('banquets.account.paid')} value={amount(data.paid, data.currency)} />
              <Row strong name={t(Number(data.left) < 0 ? 'banquets.account.toReturn' : 'banquets.account.left')} value={amount(data.left.replace('-', ''), data.currency)} />
            </dl>
            {data.deposits.length > 0 && <DepositList rows={data.deposits} currency={data.currency} />}
          </section>
          {open && <PresentCard key={data.version} id={id} data={data} />}
          {data.status === 'termine' && <InvoiceCard id={id} data={data} />}
        </>
      )}
    </AdminPage>
  )
}

function Row({ name, value, strong }: { name: string; value: string; strong?: boolean }) {
  return <div className={`flex justify-between gap-4 ${strong ? 'font-semibold' : ''}`}><dt>{name}</dt><dd className="tabular-nums">{value}</dd></div>
}

function Lines({ id, data, open }: { id: string; data: Account; open: boolean }) {
  const { t } = useTranslation()
  const act = useAct(id)
  const details = (line: AccountLine) => [line.on_date && showDates(line.on_date), `${amount(line.unit_price, data.currency)}${line.per_person ? ` ${t('banquets.quote.eachShown')}` : ''}`, Number(line.discount_percent) > 0 && t('banquets.quote.discountShown', { value: line.discount_percent.replace('.', ',') })].filter(Boolean).join(' · ')
  return (
    <section>
      <CardTitle>{t('banquets.account.lines')}</CardTitle>
      <ErrorMessage error={act.error} />
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead><tr><th>{t('banquets.quote.label')}</th><th className="text-right">{t('banquets.account.planned')}</th><th className="text-right">{t('banquets.account.billed')}</th><th className="text-right">{t('banquets.quote.totalHt')}</th></tr></thead>
          <tbody>
            {data.lines.map((line, i) => (
              <tr key={line.supplement_id ?? i} className="border-t align-top">
                <td className="py-2">
                  {line.label} {line.supplement_id && <Badge tone="info">{t('banquets.account.supplement')}</Badge>}{line.consumed && <Badge>{t('banquets.account.consumed')}</Badge>}
                  <p className="text-sm text-neutral-600">{details(line)}</p>
                  {open && line.supplement_id && <Button className="mt-2" aria-label={t('banquets.removeNamed', { name: line.label })} disabled={act.isPending} onClick={() => act.mutate({ path: `/charges/${line.supplement_id}`, method: 'DELETE' })}>{t('banquets.remove')}</Button>}
                </td>
                <td className="py-2 text-right tabular-nums">{line.supplement_id || line.consumed ? '–' : <>{line.planned.replace('.', ',')}<p className="text-sm text-neutral-600">{amount(line.planned_ht, data.currency)}</p></>}</td>
                <td className="py-2 text-right tabular-nums">{line.count.replace('.', ',')}</td>
                <td className="py-2 text-right tabular-nums">{amount(line.total_ht, data.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.lodging.length > 0 && <p className="mt-3 text-sm text-neutral-600">{t('banquets.account.lodging', { list: data.lodging.map((l) => `${l.count.replace('.', ',')} × ${l.label}`).join(', ') })}</p>}
    </section>
  )
}

function SupplementCard({ id, data }: { id: string; data: Account }) {
  const { t } = useTranslation()
  const [round, setRound] = useState(0)
  const [family, setFamily] = useState('')
  const offers = useHereQuery<Offers>('events/offers')
  const add = useAct(id, () => setRound((n) => n + 1))
  return (
    <section>
      <CardTitle>{t('banquets.account.addSupplement')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.account.supplementHelp')}</p>
      <ErrorMessage error={offers.error} />
      <Form key={round} pending={add.isPending} error={add.error} submit={t('banquets.account.add')} onSubmit={(v) => add.mutate({ path: '/charges', body: { label: v.label, on_date: v.on_date || null, quantity: decimal(v.quantity), unit_price: decimal(v.unit_price), sales_family: family } })}>
        <Field name="label" label={t('banquets.quote.label')} maxLength={200} required />
        <Field name="quantity" label={t('banquets.quote.quantity')} inputMode="decimal" defaultValue="1" required />
        <Field name="unit_price" label={t('banquets.quote.price', { currency: data.currency })} inputMode="decimal" required />
        {offers.data && <SalesFamily offers={offers.data} value={family} onChange={setFamily} />}
        <Field name="on_date" type="date" label={t('banquets.quote.onDate')} defaultValue={data.starts_on} />
      </Form>
    </section>
  )
}

function PresentCard({ id, data }: { id: string; data: Account }) {
  const { t } = useTranslation()
  const act = useAct(id)
  const done = data.status === 'termine'
  const [back, setBack] = useState({ returned: data.returned, note: data.return_note })
  const asks = data.needs_return || data.returned
  return (
    <section>
      <CardTitle>{t('banquets.account.end')}</CardTitle>
      {!done && !data.can_finish ? <p>{t('banquets.account.notYet', { date: showDates(data.starts_on) })}</p> : (
        <Form pending={act.isPending} error={act.error} submit={t(done ? 'banquets.account.correct' : 'banquets.account.finish')} onSubmit={(v) => act.mutate({ path: '/finish', body: { version: data.version, present: Number(v.present), ...(asks && { returned: back.returned, return_note: back.note }) } })}>
          <p className="text-sm text-neutral-600">{t('banquets.account.presentHelp')}</p>
          <Field name="present" type="number" min={0} label={t('banquets.account.presentLabel')} defaultValue={data.present ?? data.guaranteed ?? ''} required />
          {asks && <ReturnFields value={back} onChange={setBack} />}
        </Form>
      )}
    </section>
  )
}

function InvoiceCard({ id, data }: { id: string; data: Account }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const act = useAct(id, () => navigate(`/banquets/dossiers/${id}`))
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.account.invoice')}</CardTitle>
      <p>{t('banquets.account.invoiceHelp')}</p>
      <ErrorMessage error={act.error} />
      {data.needs_return && <p className="text-sm text-amber-800">{t('banquets.account.returnFirst')}</p>}
      {data.open_orders > 0 && <p className="text-sm text-amber-800">{t('banquets.account.openOrders', { count: data.open_orders })}</p>}
      <Button variant="primary" disabled={act.isPending || data.needs_return || data.open_orders > 0} onClick={() => act.mutate({ path: '/invoice', body: { version: data.version, total: data.total } })}>{t('banquets.account.issue', { value: amount(data.total, data.currency) })}</Button>
    </section>
  )
}

/** Facture ou pénalité, avec son reste à payer. */
export function InvoiceLink({ invoice, label }: { invoice: { id: string; number: string; total: string; left: string; currency: string; status: string }; label: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <p>
      {label} {canHere('invoice.view') ? <Link className="underline" to={`/factures/${invoice.id}`}>{invoice.number}</Link> : invoice.number} : {amount(invoice.total, invoice.currency)}
      {invoice.status === 'annulee' ? ` · ${t('banquets.account.credited')}` : Number(invoice.left) > 0 && ` · ${t('banquets.deposit.left', { value: amount(invoice.left, invoice.currency) })}`}
    </p>
  )
}

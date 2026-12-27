import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { moment, type LinenBilling, type LinenBillingProvider } from './model'
import { LinenPage } from './shared'

type Batch = LinenBilling['batches'][number]
type Invoice = LinenBilling['invoices'][number]

const day = (value: string) => new Date(`${value}T00:00`).toLocaleDateString('fr-FR')

/** Facture du prestataire face à ses lots clos (6.3). */
export function LinenBillingPage() {
  const { t } = useTranslation()
  const [chosen, setChosen] = useState('')
  const providers = useHereQuery<LinenBillingProvider[]>('laundry/batches/billing/providers')
  const provider = chosen || providers.data?.[0]?.id || ''
  const query = useHereQuery<LinenBilling>(`laundry/batches/billing?provider=${provider}`, !!provider)
  return (
    <LinenPage title={t('menu.laundry.billing')} subtitle={t('laundry.billing.help')} loading={providers.isPending} error={providers.error}>
      {providers.data?.length === 0 && <p>{t('laundry.billing.none')}</p>}
      {!!providers.data?.length && (
        <Select label={t('laundry.billing.provider')} value={provider} onChange={(e) => setChosen(e.target.value)}>
          {providers.data.map((p) => <option key={p.id} value={p.id}>{t('laundry.billing.option', { name: p.name, count: p.waiting })}</option>)}
        </Select>
      )}
      <ErrorMessage error={query.error} />
      {provider && query.isPending && <Loading />}
      {query.data && <Waiting key={provider} provider={provider} data={query.data} />}
      {query.data && <Invoices data={query.data} />}
    </LinenPage>
  )
}

function useWords(currency: string) {
  const { t } = useTranslation()
  return (batch: Batch) => [moment(batch.sent_at), t('laundry.batches.pieces', { count: batch.pieces }), batch.weight && t('laundry.batches.weightOf', { weight: Number(batch.weight).toLocaleString('fr-FR') }), batch.expected === null ? t('laundry.billing.unknown') : amount(batch.expected, currency)].filter(Boolean).join(' · ')
}

function Waiting({ provider, data }: { provider: string; data: LinenBilling }) {
  const { t } = useTranslation()
  const words = useWords(data.currency)
  const [picked, setPicked] = useState<string[]>([])
  const [invoice, setInvoice] = useState('')
  const match = useOrgMutation(() => ({ path: 'laundry/batches/billing', here: true, body: { provider_id: provider, invoice_id: invoice, batch_ids: picked } }), () => { setPicked([]); setInvoice('') })
  const chosen = data.batches.filter((b) => picked.includes(b.id))
  const known = chosen.every((b) => b.expected !== null)
  const cost = String(chosen.reduce((n, b) => n + Number(b.expected), 0))
  return (
    <form aria-label={t('laundry.billing.waiting')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); match.mutate(undefined) }}>
      <CardTitle>{t('laundry.billing.waiting')}</CardTitle>
      {data.batches.length === 0 && <p>{t('laundry.billing.noBatch')}</p>}
      <ul className="divide-y">
        {data.batches.map((b) => (
          <li key={b.id} className="py-2">
            <label className="flex items-start gap-3">
              <input type="checkbox" className="mt-1" aria-label={t('laundry.billing.select', { number: b.number })} checked={picked.includes(b.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, b.id] : picked.filter((x) => x !== b.id))} />
              <span><strong>{b.number}</strong><span className="block text-sm text-neutral-600">{words(b)}</span></span>
            </label>
          </li>
        ))}
      </ul>
      {data.batches.length > 0 && data.invoices.length === 0 && <p>{t('laundry.billing.noInvoice')}</p>}
      {data.batches.length > 0 && data.invoices.length > 0 && (
        <>
          <Select label={t('laundry.billing.invoice')} required value={invoice} onChange={(e) => setInvoice(e.target.value)}>
            <option value="">{t('laundry.choose')}</option>
            {data.invoices.map((i) => <option key={i.id} value={i.id}>{t('laundry.billing.invoiceOption', { number: i.number, date: day(i.invoiced_on), amount: amount(i.amount, data.currency) })}</option>)}
          </Select>
          {chosen.length > 0 && <p role="status">{t('laundry.billing.selected', { count: chosen.length, cost: known ? amount(cost, data.currency) : t('laundry.billing.unknown') })}</p>}
          <ErrorMessage error={match.error} />
          <Button type="submit" variant="primary" className="min-h-11" disabled={!chosen.length || !invoice || match.isPending}>{t('laundry.billing.match')}</Button>
        </>
      )}
    </form>
  )
}

function Invoices({ data }: { data: LinenBilling }) {
  const { t } = useTranslation()
  const words = useWords(data.currency)
  const remove = useOrgMutation<unknown, string>((id) => ({ path: `laundry/batches/${id}/unbill`, here: true, method: 'POST' }))
  if (data.invoices.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.billing.invoices')}</CardTitle>
      <ErrorMessage error={remove.error} />
      <ul className="divide-y">
        {data.invoices.map((i) => (
          <li key={i.id} className="space-y-1 py-3">
            <p className="flex flex-wrap items-center gap-2"><strong>{i.number}</strong> <span>{day(i.invoiced_on)}</span> <Gap invoice={i} currency={data.currency} /></p>
            <p className="text-sm">{[t('laundry.billing.facts', { amount: amount(i.amount, data.currency) }), i.expected !== null && t('laundry.billing.expected', { cost: amount(i.expected, data.currency) })].filter(Boolean).join(' · ')}</p>
            {i.batches.length === 0 && <p className="text-sm text-neutral-600">{t('laundry.billing.noMatched')}</p>}
            <ul className="text-sm text-neutral-600">
              {i.batches.map((b) => (
                <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 py-1">
                  <span><Link className="underline" to={`/linge/lots/${b.id}`}>{b.number}</Link> · {words(b)}</span>
                  <Button aria-label={t('laundry.billing.removeNamed', { number: b.number })} disabled={remove.isPending} onClick={() => remove.mutate(b.id)}>{t('laundry.billing.remove')}</Button>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Gap({ invoice, currency }: { invoice: Invoice; currency: string }) {
  const { t } = useTranslation()
  if (invoice.gap === null) return null
  const gap = Number(invoice.gap)
  if (gap === 0) return <Badge tone="good">{t('laundry.billing.even')}</Badge>
  return <Badge tone={gap > 0 ? 'warning' : 'info'}>{t(gap > 0 ? 'laundry.billing.more' : 'laundry.billing.less', { gap: amount(invoice.gap.replace('-', ''), currency) })}</Badge>
}

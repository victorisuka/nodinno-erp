import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect, Select } from '@/features/admin/shared'
import { amount, openPdf } from './billing'

type Card = components['schemas']['GiftCard']
type CardDetail = components['schemas']['GiftCardDetail']
type Method = components['schemas']['PaymentMethod']
type CustomerRow = components['schemas']['CustomerRow']

/** E55 Bons cadeaux : vente, solde, historique (section 6.6). */
export function GiftCardsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [q, setQ] = useState('')
  const [selling, setSelling] = useState(false)
  const [chosen, setChosen] = useState<string | null>(null)
  const list = useHereQuery<Card[]>(`socle/gift-cards?q=${encodeURIComponent(q)}`)
  if (!establishmentId) {
    return <AdminPage title={t('menu.socle.giftCards')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  return (
    <AdminPage title={t('menu.socle.giftCards')} loading={list.isPending} error={list.error}>
      <p className="text-sm text-neutral-600">{t('giftCards.intro')}</p>
      <Button onClick={() => setSelling(!selling)}>{t(selling ? 'common.cancel' : 'giftCards.sell')}</Button>
      {selling && <SellForm onDone={(card) => { setSelling(false); setChosen(card.id) }} />}
      <Field label={t('giftCards.code')} value={q} onChange={(e) => setQ(e.target.value)} />
      {list.data?.length === 0 && <p>{t('giftCards.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((card) => (
          <li key={card.id} className="py-2">
            <button type="button" className="font-mono underline" onClick={() => setChosen(chosen === card.id ? null : card.id)}>
              {card.code}
            </button>{' '}
            · {t('giftCards.balance', { value: amount(card.balance, card.currency), total: amount(card.amount, card.currency) })}
            {' '}· {t(`giftCards.states.${card.state}`)} · {t('giftCards.until', { date: card.valid_until })}
            {card.customer_name && ` · ${card.customer_name}`}
            {chosen === card.id && card.state === 'actif' && <PrintForm id={card.id} />}
            {chosen === card.id && <Uses id={card.id} />}
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

/** Le bon en PDF, à imprimer ou à remettre. */
function PrintForm({ id }: { id: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [error, setError] = useState<unknown>(null)
  return (
    <form
      className="mt-2 space-y-3"
      onSubmit={(e) => {
        e.preventDefault()
        setError(null)
        openPdf(`socle/gift-cards/${id}/document`, { organisationId, establishmentId }, Object.fromEntries(new FormData(e.currentTarget))).catch(setError)
      }}
    >
      <h3 className="font-medium">{t('giftCards.print.title')}</h3>
      <div className="form-grid">
        <Field name="to" maxLength={80} label={t('giftCards.print.to')} />
        <Field name="sender" maxLength={80} label={t('giftCards.print.from')} />
        <LanguageSelect name="language" defaultValue="" label={t('giftCards.print.language')} inherit={t('giftCards.print.buyerLanguage')} />
      </div>
      <label className="block space-y-1 text-sm font-medium">
        {t('giftCards.print.message')}
        <textarea name="message" className="w-full rounded border border-neutral-300 bg-white p-2 font-normal" rows={2} maxLength={300} />
      </label>
      <p className="text-sm text-neutral-600">{t('giftCards.print.help')}</p>
      <Button type="submit">{t('giftCards.print.open')}</Button>
      <ErrorMessage error={error} />
    </form>
  )
}

function Uses({ id }: { id: string }) {
  const { t } = useTranslation()
  const card = useHereQuery<CardDetail>(`socle/gift-cards/${id}`)
  if (!card.data) return null
  return (
    <div className="mt-1 text-sm">
      <p>{t('giftCards.soldBy', { number: card.data.sale_number })}</p>
      {card.data.uses.length === 0 && <p>{t('giftCards.unused')}</p>}
      {card.data.uses.map((use, index) => (
        <p key={index}>
          {new Date(use.created_at).toLocaleString('fr-FR')} · {use.payment_number} · {amount(use.amount, card.data.currency)}
          {use.reversed && ` (${t('payments.statuses.contrepasse')})`}
        </p>
      ))}
    </div>
  )
}

function SellForm({ onDone }: { onDone: (card: CardDetail) => void }) {
  const { t } = useTranslation()
  const methods = useHereQuery<Method[]>('socle/payment-methods')
  const usable = (methods.data ?? []).filter((m) => m.kind !== 'bon_cadeau')
  const [search, setSearch] = useState('')
  const [customer, setCustomer] = useState<CustomerRow | null>(null)
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`)
  const [methodId, setMethodId] = useState('')
  const [key] = useState(() => crypto.randomUUID())
  const method = usable.find((m) => m.id === (methodId || usable[0]?.id))
  const sell = useOrgMutation<CardDetail, Record<string, string>>(
    (v) => ({
      path: 'socle/gift-cards',
      here: true,
      headers: { 'Idempotency-Key': key },
      body: {
        customer_id: customer?.id,
        method_id: method?.id,
        amount: v.amount,
        ...(v.valid_until ? { valid_until: v.valid_until } : {}),
        ...(method?.kind === 'especes' && v.tendered ? { tendered: v.tendered } : {}),
      },
    }),
    onDone,
  )
  return (
    <form
      className="space-y-3 rounded border border-neutral-300 p-3"
      onSubmit={(e) => { e.preventDefault(); sell.mutate(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>) }}
    >
      {customer ? (
        <p>{t('giftCards.buyer')} : <strong>{customer.name}</strong>{' '}
          <button type="button" className="underline" onClick={() => setCustomer(null)}>{t('invoices.change')}</button></p>
      ) : (
        <>
          <Field label={t('giftCards.findBuyer')} value={search} onChange={(e) => setSearch(e.target.value)} />
          <ul className="text-sm">
            {found.data?.results.slice(0, 8).map((c) => (
              <li key={c.id}><button type="button" className="underline" onClick={() => setCustomer(c)}>{c.name} ({c.number})</button></li>
            ))}
          </ul>
        </>
      )}
      <Select label={t('payments.method')} value={method?.id ?? ''} onChange={(e) => setMethodId(e.target.value)}>
        {usable.map((m) => <option key={m.id} value={m.id}>{m.name} ({m.currency})</option>)}
      </Select>
      <Field name="amount" type="number" min="0" step="0.01" required label={t('payments.amountIn', { currency: method?.currency ?? '' })} />
      {method?.kind === 'especes' && <Field name="tendered" type="number" min="0" step="0.01" label={t('payments.tendered')} />}
      <Field name="valid_until" type="date" label={t('giftCards.validUntil')} />
      <ErrorMessage error={sell.error} />
      <Button variant="primary" type="submit" disabled={!customer || !method || sell.isPending}>{t('giftCards.sellNow')}</Button>
    </form>
  )
}

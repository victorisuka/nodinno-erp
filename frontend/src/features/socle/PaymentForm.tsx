import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'

type Method = components['schemas']['PaymentMethod']
type Payment = components['schemas']['Payment']
type CustomerRow = components['schemas']['CustomerRow']

/** Détails admis par moyen ; jamais de numéro de carte complet (RG-PAI-05). */
const DETAILS: Record<string, string[]> = {
  especes: [],
  carte: ['last4', 'terminal'],
  virement: ['bank'],
  cheque: ['bank', 'cheque_date'],
  mobile_money: ['operator', 'phone'],
  bon_cadeau: ['code'],
}

const newKey = () => crypto.randomUUID()

/**
 * E49 Encaisser. Une clé d'idempotence par saisie : un double clic ou un nouvel essai après
 * une coupure retrouve le même encaissement au lieu d'en créer un second (RG-PAI-10).
 */
export function PaymentForm({
  customer,
  invoiceId,
  originId,
  originType = 'reservation',
  amount,
  onDone,
}: {
  customer?: { id: string; name: string }
  invoiceId?: string
  /** Acompte d'une réservation : l'encaissement lui est lié (décision B5). */
  originId?: string
  /** Objet du module : « reservation » (acompte) ou « folio » (paiement pendant le séjour). */
  originType?: string
  amount?: string
  onDone?: (payment: Payment) => void
}) {
  const { t } = useTranslation()
  const methods = useHereQuery<Method[]>('socle/payment-methods')
  const [search, setSearch] = useState('')
  const [chosen, setChosen] = useState<{ id: string; name: string } | null>(customer ?? null)
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`)
  const [methodId, setMethodId] = useState('')
  const [key, setKey] = useState(newKey)
  const method = methods.data?.find((m) => m.id === (methodId || methods.data?.[0]?.id))
  const [typed, setTyped] = useState({ amount: amount ?? '', tendered: '', changeCurrency: '', code: '' })
  const cash = method?.kind === 'especes'
  const currencies = [...new Set((methods.data ?? []).map((m) => m.currency))]
  const change = useHereQuery<components['schemas']['CashChange']>(
    `socle/payments/change?${new URLSearchParams({
      amount: typed.amount || '0',
      tendered: typed.tendered || '0',
      currency: method?.currency ?? '',
      change_currency: typed.changeCurrency || method?.currency || '',
    })}`,
    cash && Number(typed.tendered) > Number(typed.amount),
  )
  const gift = useHereQuery<components['schemas']['GiftCard'] | null>(
    `socle/gift-cards/lookup?code=${encodeURIComponent(typed.code)}`,
    method?.kind === 'bon_cadeau' && typed.code.length >= 14,
  )
  const record = useOrgMutation<Payment, Record<string, string>>(
    (values) => {
      const details = Object.fromEntries((DETAILS[method?.kind ?? ''] ?? []).map((name) => [name, values[name] ?? '']))
      return {
        path: 'socle/payments',
        here: true,
        headers: { 'Idempotency-Key': key },
        body: {
          customer_id: chosen?.id,
          method_id: method?.id,
          amount: values.amount,
          reference: values.reference ?? '',
          comment: values.comment ?? '',
          details,
          origin_type: originId ? originType : values.origin_id ? 'reservation' : '',
          origin_id: originId ?? values.origin_id ?? '',
          ...(invoiceId ? { allocations: [{ invoice_id: invoiceId }] } : { oldest_first: values.oldest_first === 'on' }),
          ...(cash && values.tendered ? { tendered: values.tendered, change_currency: values.change_currency || method?.currency } : {}),
        },
      }
    },
    (payment) => {
      setKey(newKey())
      onDone?.(payment)
    },
  )

  if (methods.data?.length === 0) return <p>{t('payments.noMethod')}</p>
  return (
    <form
      className="space-y-3 rounded border border-neutral-300 p-3"
      onSubmit={(event) => {
        event.preventDefault()
        record.mutate(Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>)
      }}
    >
      {chosen ? (
        <p>
          {t('invoices.customer')} : <strong>{chosen.name}</strong>{' '}
          {!customer && (
            <button type="button" className="underline" onClick={() => setChosen(null)}>{t('invoices.change')}</button>
          )}
        </p>
      ) : (
        <>
          <Field label={t('invoices.findCustomer')} value={search} onChange={(e) => setSearch(e.target.value)} />
          <ul className="text-sm">
            {found.data?.results.slice(0, 8).map((c) => (
              <li key={c.id}>
                <button type="button" className="underline" onClick={() => setChosen({ id: c.id, name: c.name })}>
                  {c.name} ({c.number})
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      <Select label={t('payments.method')} value={method?.id ?? ''} onChange={(e) => setMethodId(e.target.value)}>
        {methods.data?.map((m) => (
          <option key={m.id} value={m.id}>{m.name} ({m.currency})</option>
        ))}
      </Select>
      <Field name="amount" type="number" min="0" step="0.01" required defaultValue={amount}
        onChange={(e) => setTyped({ ...typed, amount: e.target.value })}
        label={t('payments.amountIn', { currency: method?.currency ?? '' })} />
      {cash && (
        <div className="space-y-2 rounded bg-neutral-50 p-2">
          <Field name="tendered" type="number" min="0" step="0.01" label={t('payments.tendered')}
            onChange={(e) => setTyped({ ...typed, tendered: e.target.value })} />
          <Select name="change_currency" label={t('payments.changeCurrency')} value={typed.changeCurrency || method?.currency}
            onChange={(e) => setTyped({ ...typed, changeCurrency: e.target.value })}>
            {currencies.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
          {change.data && (
            <p role="status" className="font-medium">
              {t('payments.changeToGive', { value: `${change.data.change} ${change.data.change_currency}` })}
              {change.data.change_currency !== method?.currency && ` (${t('payments.rate', { rate: change.data.rate })})`}
            </p>
          )}
          <ErrorMessage error={change.error} />
        </div>
      )}
      <Field name="reference" label={t('payments.reference')} />
      {(DETAILS[method?.kind ?? ''] ?? []).map((name) => (
        <Field key={name} name={name} label={t(`payments.details.${name}`)}
          type={name === 'cheque_date' ? 'date' : 'text'}
          {...(name === 'code' ? { onChange: (e: { target: { value: string } }) => setTyped({ ...typed, code: e.target.value.trim().toUpperCase() }) } : {})}
          {...(name === 'last4' ? { maxLength: 4, pattern: '[0-9]{4}', inputMode: 'numeric' as const } : {})} />
      ))}
      <Field name="comment" label={t('payments.comment')} required={method?.comment_required} />
      {!invoiceId && (
        <>
          {!originId && <Field name="origin_id" label={t('payments.depositFor')} />}
          <label className="flex gap-2">
            <input type="checkbox" name="oldest_first" /> {t('payments.oldestFirst')}
          </label>
        </>
      )}
      {method?.kind === 'carte' && <p className="text-sm text-neutral-600">{t('payments.cardWarning')}</p>}
      {gift.data && (
        <p role="status" className="text-sm">
          {t('giftCards.balance', { value: `${gift.data.balance} ${gift.data.currency}`, total: `${gift.data.amount} ${gift.data.currency}` })}
          {' '}· {t(`giftCards.states.${gift.data.state}`)}
        </p>
      )}
      <ErrorMessage error={gift.error} />
      <ErrorMessage error={record.error} />
      <Button type="submit" disabled={!chosen || !method || record.isPending}>{t('payments.record')}</Button>
    </form>
  )
}

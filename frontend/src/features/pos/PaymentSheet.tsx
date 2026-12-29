import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Button, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { Approval } from './Approval'
import { inMethod, restAfter, usePrint, type Bill, type Collection, type Customer, type Method, type Part } from './bills'
import { CustomerPicker } from './CustomerPicker'
import { useAllowed } from './server'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Entry = { method: Method; amount: string; whole: boolean; reference: string; comment: string; code: string; tip: string; tendered: string; changeCurrency: string }
type Extra = { on_account?: boolean; reason?: string; approval?: { pin_id: string; pin: string } }

/** Une virgule se tape plus vite qu'un point sur nos claviers. */
const number = (value: string) => value.trim().replace(/\s/g, '').replace(',', '.')

/** E98 Encaissement : un ou plusieurs moyens, la monnaie, le client à facturer (6.4 à 6.6). */
export function PaymentSheet({ part, onClose }: { part: Part; onClose: () => void }) {
  const { t } = useTranslation()
  const [customer, setCustomer] = useState<Customer | null>(null)
  const [paid, setPaid] = useState<Entry[]>([])
  // Une clé par panneau : renvoyé après une coupure, le paiement ne compte qu'une fois (RG-ADD-07).
  const [key] = useState(() => crypto.randomUUID())
  const [done, setDone] = useState<Bill | null>(null)
  const collection = useHereQuery<Collection>(`pos/bills/${part.id}/collection`, !done)
  const settle = useOrgMutation<Bill, { payments: Entry[] } & Extra>(({ payments, ...extra }) => ({
    path: `pos/bills/${part.id}/settle`, here: true, headers: { 'Idempotency-Key': key },
    body: {
      ...extra, customer_id: customer?.id ?? null,
      payments: payments.map((p) => ({
        method_id: p.method.id, reference: p.reference, comment: p.comment,
        ...(p.whole ? {} : { amount: p.amount }),
        ...(Number(p.tip) > 0 ? { tip: p.tip } : {}),
        ...(p.code ? { details: { code: p.code } } : {}),
        ...(p.tendered ? { tendered: p.tendered, change_currency: p.changeCurrency } : {}),
      })),
    },
  }), setDone)
  if (done) return <Settled bill={done} onClose={onClose} />
  const data = collection.data
  const rest = restAfter(part.total, paid)
  const zero = Number(part.total) === 0
  return (
    <Sheet title={t('pos.bills.collect', { amount: amount(part.total, part.currency) })} onClose={onClose}>
      <ErrorMessage error={collection.error} />
      {!data && !collection.error && <Loading />}
      {data && data.register_name === null && <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t('pos.bills.noRegister')}</p>}
      {data?.register_name && (zero ? <Zero pending={settle.isPending} error={settle.error} onRun={(extra) => settle.mutate({ payments: [], ...extra })} /> : (
        <>
          {part.loyalty_points > 0 ? <p>{t('pos.bills.customer')} <strong>{part.loyalty_member}</strong></p> : <Payer customer={customer} onChange={setCustomer} />}
          {paid.length > 0 && (
            <ul className="space-y-1">
              {paid.map((p, i) => (
                <li key={i} className="flex items-center justify-between gap-2">
                  <span>
                    {p.method.name} · {amount(p.amount, p.method.currency)}
                    {Number(p.tip) > 0 && ` · ${t('pos.bills.withTip', { amount: amount(p.tip, p.method.currency) })}`}
                  </span>
                  <Button className="min-h-11" aria-label={t('pos.bills.removePayment', { name: p.method.name })} onClick={() => setPaid(paid.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>
                </li>
              ))}
            </ul>
          )}
          <p className="flex justify-between text-lg font-semibold"><span>{t('pos.bills.rest')}</span><span className="tabular-nums">{amount(rest.toFixed(4), part.currency)}</span></p>
          <PaymentEntry key={paid.length} data={data} currency={part.currency} rest={rest} pending={settle.isPending}
            onAdd={(entry) => setPaid([...paid, entry])} onPay={(entry) => settle.mutate({ payments: [...paid, entry] })} />
          <ErrorMessage error={settle.error} />
          {customer?.on_account && <Button className="min-h-12 w-full" disabled={settle.isPending} onClick={() => settle.mutate({ payments: paid, on_account: true })}>{t('pos.bills.onAccount')}</Button>}
          <Leaving pending={settle.isPending} onLeave={(reason) => settle.mutate({ payments: paid, reason })} />
        </>
      ))}
    </Sheet>
  )
}

function Payer({ customer, onChange }: { customer: Customer | null; onChange: (customer: Customer | null) => void }) {
  const { t } = useTranslation()
  const [searching, setSearching] = useState(false)
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>{t('pos.bills.customer')} <strong>{customer?.name ?? t('pos.bills.walkIn')}</strong></span>
        {customer
          ? <Button className="min-h-11" onClick={() => onChange(null)}>{t('pos.bills.removeCustomer')}</Button>
          : <Button className="min-h-11" aria-expanded={searching} onClick={() => setSearching(!searching)}>{t('pos.bills.chooseCustomer')}</Button>}
      </div>
      {searching && !customer && <CustomerPicker onPick={(c) => { onChange(c); setSearching(false) }} />}
    </div>
  )
}

function PaymentEntry({ data, currency, rest, pending, onAdd, onPay }: { data: Collection; currency: string; rest: number; pending: boolean; onAdd: (entry: Entry) => void; onPay: (entry: Entry) => void }) {
  const { t } = useTranslation()
  const [methodId, setMethodId] = useState<string | null>(() => {
    const cash = data.methods.filter((m) => m.kind === 'especes')
    return (cash.find((m) => m.currency === currency) ?? cash[0] ?? data.methods[0])?.id ?? null
  })
  const method = data.methods.find((m) => m.id === methodId)
  // Tant que rien n'est tapé, le montant est ce qui reste.
  const [typed, setTyped] = useState<string | null>(null)
  const [values, setValues] = useState({ reference: '', comment: '', code: '', tip: '', tendered: '', changeCurrency: '' })
  if (!method) return <p>{t('pos.bills.noMethod')}</p>
  const cash = method.kind === 'especes'
  const suggested = inMethod(rest, method)
  const value = number(typed ?? suggested)
  const whole = Number(value) === Number(suggested)
  const covers = Number(value) >= Number(suggested)
  const changeCurrency = values.changeCurrency || method.currency
  const target = data.methods.find((m) => m.currency === changeCurrency)
  // Le pourboire s'ajoute : il ne règle rien, mais il sort de ce que le client donne.
  const tip = method.kind === 'bon_cadeau' ? '' : number(values.tip)
  const taken = Number(value) + (Number(tip) || 0)
  const back = (Number(number(values.tendered)) - taken) * (target ? Number(method.rate) / Number(target.rate) : 1)
  const set = (name: keyof typeof values) => (e: { target: { value: string } }) => setValues({ ...values, [name]: e.target.value })
  const entry: Entry = { method, amount: value, whole, ...values, tip, code: values.code.trim().toUpperCase(), tendered: cash ? number(values.tendered) : '', changeCurrency }
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (covers) onPay(entry); else onAdd(entry) }}>
      <div role="group" aria-label={t('pos.bills.method')} className="flex flex-wrap gap-2">
        {data.methods.map((m) => (
          <Button key={m.id} className="min-h-12" aria-pressed={m.id === method.id} variant={m.id === method.id ? 'primary' : undefined} onClick={() => { setMethodId(m.id); setTyped(null) }}>{m.name} ({m.currency})</Button>
        ))}
      </div>
      <Field label={t('pos.bills.amount', { currency: method.currency })} inputMode="decimal" required value={typed ?? suggested.replace('.', ',')} onChange={(e) => setTyped(e.target.value)} />
      {method.needs_reference && <Field label={t('pos.bills.reference')} required maxLength={100} value={values.reference} onChange={set('reference')} />}
      {method.kind === 'bon_cadeau' && <Field label={t('pos.bills.giftCode')} required maxLength={40} value={values.code} onChange={set('code')} />}
      {method.needs_comment && <Field label={t('pos.bills.comment')} required maxLength={300} value={values.comment} onChange={set('comment')} />}
      {method.kind !== 'bon_cadeau' && <Field label={t('pos.bills.tip', { currency: method.currency })} inputMode="decimal" value={values.tip} onChange={set('tip')} />}
      {cash && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={t('pos.bills.tendered', { currency: method.currency })} inputMode="decimal" value={values.tendered} onChange={set('tendered')} />
          {data.change_currencies.length > 1 && (
            <Select label={t('pos.bills.changeIn')} value={changeCurrency} onChange={set('changeCurrency')}>
              {data.change_currencies.map((c) => <option key={c} value={c}>{c}</option>)}
            </Select>
          )}
        </div>
      )}
      {cash && back > 0 && (target || changeCurrency === method.currency) && <p role="status" className="font-medium">{t('pos.bills.changeAbout', { amount: amount(back.toFixed(4), changeCurrency) })}</p>}
      <Button type="submit" variant="primary" className="min-h-14 w-full text-base" disabled={pending || !(Number(value) > 0) || !(taken >= Number(value))}>
        {covers ? t('pos.bills.confirm', { amount: amount(taken, method.currency) }) : t('pos.bills.addPayment')}
      </Button>
    </form>
  )
}

/** Décision d'un responsable : la facture est émise et reste due (14.3). */
function Leaving({ pending, onLeave }: { pending: boolean; onLeave: (reason: string) => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  if (!allowed('bill.refund')) return null
  if (!asking) return <button type="button" className="min-h-11 text-sm underline" onClick={() => setAsking(true)}>{t('pos.bills.leave')}</button>
  return (
    <form className="space-y-3 border-t border-neutral-200 pt-3" onSubmit={(e) => { e.preventDefault(); if (reason.trim()) onLeave(reason) }}>
      <p>{t('pos.bills.leaveHelp')}</p>
      <Field label={t('pos.bills.leaveReason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
      <Button type="submit" variant="danger" className="min-h-12 w-full" disabled={pending || !reason.trim()}>{t('pos.bills.leaveConfirm')}</Button>
    </form>
  )
}

function Zero({ pending, error, onRun }: { pending: boolean; error: unknown; onRun: (extra: Extra) => void }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  // Une fois l'accord demandé, un PIN faux ne referme pas le panneau de l'accord.
  const [approval, setApproval] = useState(false)
  const refused = error instanceof ApiError && error.code === 'ACCORD_REQUIS'
  const asks = approval || refused
  return (
    <>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (reason.trim() && !asks) onRun({ reason }) }}>
        <p>{t('pos.bills.zero')}</p>
        <Field label={t('pos.order.reason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
        <ErrorMessage error={refused ? null : error} />
        {!asks && <Button type="submit" variant="primary" className="min-h-12 w-full" disabled={pending || !reason.trim()}>{t('pos.bills.zeroConfirm')}</Button>}
      </form>
      {asks && <Approval ready={!!reason.trim()} pending={pending} onAgree={(agreed) => { setApproval(true); onRun({ reason, approval: agreed }) }} />}
    </>
  )
}

function Settled({ bill, onClose }: { bill: Bill; onClose: () => void }) {
  const { t } = useTranslation()
  const print = usePrint()
  const changes = bill.payments.filter((p) => p.change !== null)
  return (
    <Sheet title={t('pos.bills.done')} onClose={onClose}>
      {bill.invoice_number && <p>{bill.invoice_number} · <strong>{amount(bill.total, bill.currency)}</strong></p>}
      {changes.map((p, i) => <p key={i} role="status" className="rounded-lg bg-emerald-100 px-4 py-3 text-center text-2xl font-semibold text-emerald-900">{t('pos.bills.change', { amount: amount(p.change, p.change_currency) })}</p>)}
      {bill.left_due && <p>{t('pos.bills.unpaid')}</p>}
      <ErrorMessage error={print.error} />
      <div className="flex flex-wrap gap-2">
        {bill.invoice_number && <Button variant="primary" className="min-h-14 grow" disabled={print.isPending} onClick={() => print.mutate({ id: bill.id, document: 'ticket' })}>{t('pos.bills.ticket')}</Button>}
        <Button className="min-h-14 grow" onClick={onClose}>{t('pos.bills.finish')}</Button>
      </div>
    </Sheet>
  )
}

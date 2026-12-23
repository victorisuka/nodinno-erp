import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Field } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { inMethod } from '../bills'
import type { Order } from '../orders'
import { usePlaceName } from '../place'
import { useKeepOrder } from '../orders'
import { useAllowed } from '../server'
import { ErrorMessage } from '../shared'
import { Sheet } from '../Sheet'
import { due, settle } from './engine'
import { person, useOffline, type Drawer, type Receipt, type Slip } from './store'

const number = (value: string) => value.trim().replace(/\s/g, '').replace(',', '.')
const hour = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** Sans réseau : l'addition entière, en espèces, dans la caisse ouverte avant la coupure (9.2). */
export function OfflineBill({ order, busy }: { order: Order; busy: boolean }) {
  const { t } = useTranslation()
  const [paying, setPaying] = useState(false)
  const local = useOffline((state) => state.orders[order.id])
  const settles = useAllowed()('bill.settle')
  const cash = useOffline(() => person()?.cash ?? null)
  const rest = due(order)
  const waiting = order.lines.some((l) => l.status === 'saisie') && !order.pay_first
  const collects = order.status === 'ouverte' && settles && rest !== 0
  return (
    <section aria-label={t('pos.bills.title')} className="space-y-3 border-t border-neutral-200 pt-3">
      {collects && (!cash || rest === null ? <p className="text-sm text-neutral-600">{t(cash ? 'pos.offline.errors.needsNetwork' : 'pos.offline.noCash')}</p>
        : waiting ? <p className="text-sm text-neutral-600">{t('pos.bills.sendFirst')}</p>
        : <Button variant="primary" className="min-h-12 w-full" disabled={busy} onClick={() => setPaying(true)}>{t('pos.offline.collect')}</Button>)}
      {local?.receipt && <Provisional order={order} receipt={local.receipt} />}
      {local?.slips.map((slip, i) => <Announce key={slip.at + i} order={order} slip={slip} />)}
      {paying && cash && rest !== null && <CashSheet order={order} rest={rest} cash={cash} onClose={() => setPaying(false)} />}
    </section>
  )
}

function CashSheet({ order, rest, cash, onClose }: { order: Order; rest: number; cash: Drawer; onClose: () => void }) {
  const { t } = useTranslation()
  const keepOrder = useKeepOrder()
  const [methodId, setMethodId] = useState((cash.methods.find((m) => m.currency === order.currency) ?? cash.methods[0])?.id)
  const [values, setValues] = useState({ tip: '', tendered: '', change: '' })
  const [error, setError] = useState<unknown>(null)
  const method = cash.methods.find((m) => m.id === methodId)
  if (!method) return <Sheet title={t('pos.offline.collect')} onClose={onClose}><p>{t('pos.bills.noMethod')}</p></Sheet>
  const wanted = inMethod(rest, method)
  const tip = number(values.tip)
  const taken = Number(wanted) + (Number(tip) || 0)
  const currency = values.change || method.currency
  const target = cash.methods.find((m) => m.currency === currency) ?? method
  const back = (Number(number(values.tendered)) - taken) * Number(method.rate) / Number(target.rate)
  const set = (name: keyof typeof values) => (e: { target: { value: string } }) => setValues({ ...values, [name]: e.target.value })
  return (
    <Sheet title={t('pos.bills.collect', { amount: amount(rest.toFixed(4), order.currency) })} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => {
        e.preventDefault()
        try {
          settle(order.id, { method_id: method.id, tip, tendered: number(values.tendered), change_currency: currency })
          keepOrder(useOffline.getState().orders[order.id].order)
          onClose()
        } catch (failure) { setError(failure) }
      }}>
        <p className="text-neutral-600">{t('pos.offline.cashOnly')}</p>
        {cash.methods.length > 1 && (
          <div role="group" aria-label={t('pos.bills.method')} className="flex flex-wrap gap-2">
            {cash.methods.map((m) => <Button key={m.id} className="min-h-12" aria-pressed={m.id === methodId} variant={m.id === methodId ? 'primary' : undefined} onClick={() => setMethodId(m.id)}>{m.name} ({m.currency})</Button>)}
          </div>
        )}
        <p className="flex justify-between text-lg font-semibold"><span>{t('pos.bills.rest')}</span><span className="tabular-nums">{amount(wanted, method.currency)}</span></p>
        <Field label={t('pos.bills.tip', { currency: method.currency })} inputMode="decimal" value={values.tip} onChange={set('tip')} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={t('pos.bills.tendered', { currency: method.currency })} inputMode="decimal" value={values.tendered} onChange={set('tendered')} />
          {cash.change_currencies.length > 1 && (
            <Select label={t('pos.bills.changeIn')} value={currency} onChange={set('change')}>
              {cash.change_currencies.map((c) => <option key={c} value={c}>{c}</option>)}
            </Select>
          )}
        </div>
        {back > 0 && <p role="status" className="font-medium">{t('pos.bills.changeAbout', { amount: amount(back.toFixed(4), target.currency) })}</p>}
        <ErrorMessage error={error} />
        <Button type="submit" variant="primary" className="min-h-14 w-full text-base" disabled={!(taken >= Number(wanted))}>{t('pos.bills.confirm', { amount: amount(taken, method.currency) })}</Button>
      </form>
    </Sheet>
  )
}

/** Papier provisoire, imprimé seul par le navigateur. */
function Paper({ title, button, since, children }: { title: string; button: string; since?: string; children: React.ReactNode }) {
  const { t } = useTranslation()
  // Le reçu s'ouvre de lui-même après le paiement : la monnaie à rendre s'y lit.
  const [shown, setShown] = useState(() => !!since && Date.now() - Date.parse(since) < 3000)
  return (
    <>
      <Button className="min-h-11 w-full" onClick={() => setShown(true)}>{button}</Button>
      {shown && (
        <Sheet title={title} onClose={() => setShown(false)}>
          <div className="print-alone space-y-3">{children}</div>
          <Button variant="primary" className="min-h-12 w-full" onClick={() => window.print()}>{t('pos.offline.print')}</Button>
        </Sheet>
      )}
    </>
  )
}

/** Reçu provisoire (RG-HLI-04) : jamais une facture, son numéro viendra du serveur. */
function Provisional({ order, receipt }: { order: Order; receipt: Receipt }) {
  const { t } = useTranslation()
  const placeName = usePlaceName()
  return (
    <Paper since={receipt.at} title={t('pos.offline.receipt')} button={t('pos.offline.showReceipt', { reference: receipt.reference })}>
      <p className="text-center text-lg font-bold uppercase">{t('pos.offline.receipt')}</p>
      <p className="text-center">{order.outlet_name}<br />{placeName(order)}<br />{receipt.reference} · {hour(receipt.at)}</p>
      <table className="w-full tabular-nums">
        <tbody>
          {order.lines.filter((l) => l.quantity > l.cancelled_quantity).map((l) => (
            <tr key={l.id}><td>{l.quantity - l.cancelled_quantity} × {l.name}</td><td className="text-right">{amount(l.amount, order.currency)}</td></tr>
          ))}
          <tr className="border-t border-neutral-900 font-bold"><td className="pt-1">{t('pos.order.total')}</td><td className="pt-1 text-right">{amount(order.total, order.currency)}</td></tr>
          <tr><td>{t('pos.offline.paidCash')}</td><td className="text-right">{amount(receipt.amount, receipt.currency)}</td></tr>
          {Number(receipt.tip) > 0 && <tr><td>{t('pos.bills.tip', { currency: receipt.currency })}</td><td className="text-right">{amount(receipt.tip, receipt.currency)}</td></tr>}
          {receipt.tendered && <tr><td>{t('pos.bills.tendered', { currency: receipt.currency })}</td><td className="text-right">{amount(receipt.tendered, receipt.currency)}</td></tr>}
          {receipt.tendered && <tr><td>{t('pos.offline.changeGiven')}</td><td className="text-right">{amount(receipt.change.split(' ')[0], receipt.change.split(' ')[1])}</td></tr>}
        </tbody>
      </table>
      <p className="text-center font-semibold">{t('pos.offline.notInvoice')}</p>
    </Paper>
  )
}

/** Bon à porter en cuisine : l'écran du poste ne le recevra qu'au retour du réseau. */
function Announce({ order, slip }: { order: Order; slip: Slip }) {
  const { t } = useTranslation()
  const placeName = usePlaceName()
  if (!slip.lines.length) return null
  const stations = [...new Set(slip.lines.map((l) => l.station))]
  return (
    <div className="space-y-2 rounded-lg border-2 border-amber-600 bg-amber-50 p-3 text-amber-950">
      <p className="font-semibold">{t('pos.offline.announce')}</p>
      <Paper title={t('pos.offline.slip')} button={t('pos.offline.showSlip', { time: new Date(slip.at).toLocaleTimeString('fr-FR', { timeStyle: 'short' }) })}>
        <p className="text-center text-lg font-bold">{placeName(order)} · {order.server_name}<br />{hour(slip.at)}</p>
        {stations.map((station) => (
          <section key={station}>
            <h3 className="border-b border-neutral-900 font-bold uppercase">{station || t('pos.offline.noStation')}</h3>
            <ul>
              {slip.lines.filter((l) => l.station === station).map((l, i) => (
                <li key={i} className="py-1"><strong className="text-lg">{l.quantity} × {l.name}</strong>{l.details.length > 0 && <span className="block">{l.details.join(' · ')}</span>}</li>
              ))}
            </ul>
          </section>
        ))}
      </Paper>
    </div>
  )
}

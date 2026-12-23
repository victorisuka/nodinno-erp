import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { quantity, unpaid, usePrint, type Bill, type Part } from './bills'
import { useOrderAction, type Order } from './orders'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Stay = components['schemas']['PosStay']

const day = (value: string) => value.split('-').reverse().join('/')

/** Client installé à l'hôtel. Le terminal ne montre ni pièce, ni solde, ni plafond (7.1). */
function StayPicker({ hotel, room = '', onPick }: { hotel: string | null; room?: string; onPick: (stay: Stay) => void }) {
  const { t } = useTranslation()
  // Servie en chambre : son numéro est déjà connu, la personne se vérifie toujours.
  const [search, setSearch] = useState(room)
  const query = search.trim()
  const found = useHereQuery<Stay[]>(`pos/stays?q=${encodeURIComponent(query)}`, query.length > 0)
  return (
    <div className="space-y-3">
      <Field label={t('pos.room.find', { hotel })} value={search} autoComplete="off" autoFocus onChange={(e) => setSearch(e.target.value)} />
      <ErrorMessage error={found.error} />
      {query && found.data?.length === 0 && <p>{t('pos.room.none')}</p>}
      {query && (
        <ul className="space-y-2">
          {found.data?.map((stay) => (
            <li key={stay.stay_id}>
              <button type="button" className="min-h-14 w-full rounded-lg border border-neutral-300 bg-white px-3 py-2 text-left hover:bg-neutral-50" onClick={() => onPick(stay)}>
                <strong>{t('pos.room.room', { number: stay.room })}</strong> · {stay.names}
                <span className="block text-sm text-neutral-600">{t('pos.room.until', { date: day(stay.departure) })}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Chosen({ stay, onBack }: { stay: Stay; onBack: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-neutral-100 px-3 py-2">
      <span><strong className="text-lg">{t('pos.room.room', { number: stay.room })}</strong><span className="block">{stay.names}</span></span>
      <Button className="min-h-11" onClick={onBack}>{t('pos.room.other')}</Button>
    </div>
  )
}

/** Mettre une part sur la chambre : ni paiement, ni facture ici ; la facture viendra au départ. */
export function RoomChargeSheet({ part, hotel, room, onClose }: { part: Part; hotel: string | null; room?: string; onClose: () => void }) {
  const { t } = useTranslation()
  const print = usePrint()
  const [key] = useState(() => crypto.randomUUID())
  const [stay, setStay] = useState<Stay | null>(null)
  const [done, setDone] = useState<Bill | null>(null)
  const charge = useOrgMutation<Bill>(() => ({
    path: `pos/bills/${part.id}/charge-to-room`, here: true, headers: { 'Idempotency-Key': key }, body: { stay_id: stay?.stay_id },
  }), setDone)
  if (done) {
    return (
      <Sheet title={t('pos.room.done')} onClose={onClose}>
        <p role="status" className="rounded-lg bg-emerald-100 px-4 py-3 text-center text-lg font-semibold text-emerald-900">
          {t('pos.room.doneText', { amount: amount(done.total, done.currency), number: done.room_charge?.room })}
        </p>
        <p>{t('pos.room.sign')}</p>
        <ErrorMessage error={print.error} />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" className="min-h-12 grow" disabled={print.isPending} onClick={() => print.mutate({ id: done.id, document: 'ticket' })}>{t('pos.room.slip')}</Button>
          <Button className="min-h-12 grow" onClick={onClose}>{t('pos.bills.finish')}</Button>
        </div>
      </Sheet>
    )
  }
  return (
    <Sheet title={t('pos.room.title')} onClose={onClose}>
      {!stay && <StayPicker hotel={hotel} room={room} onPick={(picked) => { charge.reset(); setStay(picked) }} />}
      {stay && (
        <>
          <Chosen stay={stay} onBack={() => setStay(null)} />
          {stay.refusal
            ? <p role="alert" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t(`pos.room.refusals.${stay.refusal}`)}</p>
            : <p>{t('pos.room.check')}</p>}
          <ErrorMessage error={charge.error} />
          <Button variant="primary" className="min-h-12 w-full" disabled={charge.isPending || !!stay.refusal} onClick={() => charge.mutate(undefined)}>
            {t('pos.room.confirm', { amount: amount(part.total, part.currency), number: stay.room })}
          </Button>
        </>
      )}
    </Sheet>
  )
}

/** Repas compris dans le séjour : on coche ce que le client a pris, dans la limite de ses droits (7.5). */
export function InclusionSheet({ order, onClose }: { order: Order; onClose: () => void }) {
  const { t } = useTranslation()
  const [stay, setStay] = useState<Stay | null>(null)
  const [taken, setTaken] = useState<Record<string, number>>({})
  const save = useOrderAction<void>(() => ({
    path: `pos/orders/${order.id}/inclusions`,
    body: { version: order.version, stay_id: stay?.stay_id, items: Object.entries(taken).filter(([, n]) => n > 0).map(([line_id, n]) => ({ line_id, quantity: n })) },
  }), onClose)
  const pick = (picked: Stay | null) => { save.reset(); setTaken({}); setStay(picked) }
  const rows = unpaid(order).filter((row) => row.line.meal && row.left >= 1)
  const used = (meal: string) => rows.filter((r) => r.line.meal === meal).reduce((sum, r) => sum + (taken[r.line.id] ?? 0), 0)
  const total = Object.values(taken).reduce((sum, n) => sum + n, 0)
  return (
    <Sheet title={t('pos.included.title')} onClose={onClose}>
      {!stay && <StayPicker hotel={order.hotel_name} room={order.room} onPick={pick} />}
      {stay && (
        <>
          <Chosen stay={stay} onBack={() => pick(null)} />
          {stay.meals.length === 0 && <p>{t('pos.included.noRight')}</p>}
          <ul className="flex flex-wrap gap-2">
            {stay.meals.map((m) => <li key={m.meal}><Badge tone={m.left ? 'good' : 'neutral'}>{t('pos.included.rights', { meal: t(`pos.meals.${m.meal}`), left: m.left, total: m.total })}</Badge></li>)}
          </ul>
          {stay.meals.length > 0 && (
            <ul className="divide-y divide-neutral-200">
              {rows.map(({ line, left }) => {
                const mine = taken[line.id] ?? 0
                const right = stay.meals.find((m) => m.meal === line.meal)?.left ?? 0
                const set = (value: number) => setTaken({ ...taken, [line.id]: value })
                return (
                  <li key={line.id} className="flex flex-wrap items-center gap-2 py-2">
                    <span className="min-w-0 flex-1">{line.name} <span className="text-sm text-neutral-600">{t('pos.bills.left', { value: quantity(left - mine) })}</span></span>
                    <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.included.less', { name: line.name })} disabled={!mine} onClick={() => set(mine - 1)}>−</Button>
                    <output className="w-10 text-center font-semibold tabular-nums">{mine}</output>
                    <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.included.more', { name: line.name })} disabled={mine + 1 > left || used(line.meal ?? '') >= right} onClick={() => set(mine + 1)}>+</Button>
                  </li>
                )
              })}
            </ul>
          )}
          <ErrorMessage error={save.error} />
          <Button variant="primary" className="min-h-12 w-full" disabled={save.isPending || !total} onClick={() => save.mutate()}>{t('pos.included.confirm')}</Button>
        </>
      )}
    </Sheet>
  )
}

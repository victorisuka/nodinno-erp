import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { CAUSES, STATES, count, only, pieces, useOptions, useSupply, type LinenBoard, type LinenDiscard } from './model'

const PLACE_ORDER = (board: LinenBoard) => STATES.flatMap((s) => board.places.filter((p) => p.state === s))

function PlaceSelect({ board, label, value, except, onChange }: { board: LinenBoard; label: string; value: string; except?: string; onChange: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={label} required value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('laundry.choose')}</option>
      {PLACE_ORDER(board).filter((p) => p.id !== except).map((p) => <option key={p.id} value={p.id}>{p.name} ({t(`laundry.states.${p.state}`)})</option>)}
    </Select>
  )
}

/** Déplacer du linge, ou en mettre en circulation : plusieurs types en un geste. */
export function MoveForm({ board, entering, onDone, onCancel }: { board: LinenBoard; entering: boolean; onDone: () => void; onCancel: () => void }) {
  const { t } = useTranslation()
  // Le même geste, renvoyé après une coupure, ne compte qu'une fois.
  const [gesture] = useState(() => crypto.randomUUID())
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [typed, setTyped] = useState<Record<string, string>>({})
  const [note, setNote] = useState('')
  // Linge neuf : il sort du Stock dans le même geste (RG-LIN-05). Vide : déjà dans l'hôtel.
  const supply = useSupply()
  const linked = entering && board.types.some((row) => row.linked)
  const depots = [...new Map(supply.data?.items.filter((i) => i.unit === 'piece').flatMap((i) => i.places).map((p) => [p.warehouse_id, { id: p.warehouse_id, name: p.name }])).values()]
  const [fresh, setFresh] = useState(true)
  const [chosen, setChosen] = useState<string | null>(null)
  const depot = chosen ?? only(depots)
  const buying = linked && fresh
  const present = new Map(board.places.find((p) => p.id === from)?.lines.map((l) => [l.linen_type_id, l.quantity]))
  const shown = entering ? board.types.filter((row) => !buying || row.linked) : board.types.filter((row) => present.has(row.id))
  const lines = shown.flatMap((row) => {
    const quantity = pieces(typed[row.id] ?? '')
    return quantity ? [{ linen_type_id: row.id, quantity }] : []
  })
  const send = useOrgMutation(() => ({
    path: 'laundry/movements', here: true, body: { gesture_id: gesture, from_place_id: entering ? null : from, to_place_id: to, lines, note, ...(linked && (fresh ? { warehouse_id: depot } : { already_ours: true })) },
  }), onDone)
  const total = lines.reduce((n, l) => n + l.quantity, 0)
  return (
    <form aria-label={t(entering ? 'laundry.enter' : 'laundry.move')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{t(entering ? 'laundry.enter' : 'laundry.move')}</CardTitle>
      {entering && <p className="text-sm text-neutral-600">{t('laundry.enterHelp')}</p>}
      {linked && (
        <div className="space-y-3">
          <fieldset className="flex flex-wrap gap-4">
            <legend className="sr-only">{t('laundry.origin.label')}</legend>
            {[true, false].map((value) => <label key={String(value)} className="flex min-h-11 items-center gap-2"><input type="radio" name="origin" checked={fresh === value} onChange={() => { setFresh(value); setTyped({}) }} /> {t(value ? 'laundry.origin.stock' : 'laundry.origin.ours')}</label>)}
          </fieldset>
          {fresh && (
            <Select label={t('laundry.origin.warehouse')} required value={depot} onChange={(e) => setChosen(e.target.value)}>
              <option value="">{t('laundry.choose')}</option>
              {depots.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          )}
          <p className="text-sm text-neutral-600">{t(fresh ? 'laundry.origin.stockHelp' : 'laundry.origin.oursHelp')}</p>
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        {!entering && <PlaceSelect board={board} label={t('laundry.from')} value={from} onChange={(id) => { setFrom(id); setTyped({}); if (id === to) setTo('') }} />}
        <PlaceSelect board={board} label={t(entering ? 'laundry.putIn' : 'laundry.to')} value={to} except={from} onChange={setTo} />
      </div>
      {!entering && from && shown.length === 0 && <p>{t('laundry.emptyPlace')}</p>}
      <ul className="divide-y">
        {shown.map((row) => (
          <li key={row.id} className="flex flex-wrap items-end gap-3 py-2">
            <div className="min-w-40 flex-1 self-center"><p className="font-semibold">{row.name}</p>{!entering && <p className="text-sm text-neutral-600">{t('laundry.present', { count: present.get(row.id) })}</p>}</div>
            <Field label={t('laundry.quantity')} aria-label={t('laundry.quantityOf', { name: row.name })} className="w-28" inputMode="numeric" pattern="[0-9]*" value={typed[row.id] ?? ''} onChange={(e) => setTyped({ ...typed, [row.id]: e.target.value })} />
            {!entering && <Button className="min-h-11" aria-label={t('laundry.allOf', { name: row.name })} onClick={() => setTyped({ ...typed, [row.id]: String(present.get(row.id)) })}>{t('laundry.all')}</Button>}
          </li>
        ))}
      </ul>
      <Field label={t('laundry.note')} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
      <ErrorMessage error={send.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!total || !to || (buying && !depot) || (!entering && !from) || send.isPending}>
        {total ? t(entering ? 'laundry.enterCount' : 'laundry.moveCount', { count: total }) : t(entering ? 'laundry.enter' : 'laundry.move')}
      </Button>
    </form>
  )
}

/** Rebut, perte ou vol : au-dessus du seuil, une autre personne l'approuve (RG-LIN-04). */
export function DiscardForm({ board, onDone, onCancel }: { board: LinenBoard; onDone: (row: LinenDiscard) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const options = useOptions()
  const [gesture] = useState(() => crypto.randomUUID())
  const [place, setPlace] = useState('')
  const [type, setType] = useState('')
  const [quantity, setQuantity] = useState('')
  const [cause, setCause] = useState<(typeof CAUSES)[number]>('rebut')
  const [reason, setReason] = useState('')
  const present = board.places.find((p) => p.id === place)?.lines ?? []
  const names = new Map(board.types.map((row) => [row.id, row.name]))
  const send = useOrgMutation<LinenDiscard>(() => ({
    path: 'laundry/discards', here: true, body: { gesture_id: gesture, place_id: place, linen_type_id: type, quantity: pieces(quantity), cause, reason },
  }), onDone)
  const limit = options.data?.approval_pieces
  const waits = limit !== undefined && (pieces(quantity) ?? 0) > limit
  return (
    <form aria-label={t('laundry.discard')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{t('laundry.discard')}</CardTitle>
      <div className="grid gap-4 sm:grid-cols-2">
        <PlaceSelect board={board} label={t('laundry.from')} value={place} onChange={(id) => { setPlace(id); setType('') }} />
        <Select label={t('laundry.linen')} required value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">{t('laundry.choose')}</option>
          {present.map((l) => <option key={l.linen_type_id} value={l.linen_type_id}>{t('laundry.presentOption', { name: names.get(l.linen_type_id), quantity: count(l.quantity) })}</option>)}
        </Select>
        <Field label={t('laundry.quantity')} required inputMode="numeric" pattern="[0-9]*" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
        <Select label={t('laundry.cause')} value={cause} onChange={(e) => setCause(e.target.value as typeof cause)}>
          {CAUSES.map((c) => <option key={c} value={c}>{t(`laundry.causes.${c}`)}</option>)}
        </Select>
      </div>
      <Field label={t('laundry.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      {waits && <p className="text-sm text-neutral-600">{t('laundry.needsApproval')}</p>}
      <ErrorMessage error={send.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!place || !type || !pieces(quantity) || !reason.trim() || send.isPending}>{t(waits ? 'laundry.askDiscard' : 'laundry.discard')}</Button>
    </form>
  )
}

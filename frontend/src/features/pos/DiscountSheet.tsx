import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Button, Field } from '@/components/ui'
import { amount } from '@/features/socle/billing'
import { Approval } from './Approval'
import { payable, type Part } from './bills'
import { useOrderAction, type Line, type Order } from './orders'
import { Reason, Stepper } from './Reason'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

const REASONS = ['late', 'quality', 'loyal', 'gesture']
type Approved = { pin_id: string; pin: string }

/**
 * Remise sur une ligne ou sur une part, ou article offert (6.3). Chacun remise jusqu'au plafond de
 * son rôle ; au-delà, un responsable donne son accord par code PIN.
 */
export function DiscountSheet({ order, line, part, onClose }: { order: Order; line?: Line; part?: Part; onClose: () => void }) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<'percent' | 'amount' | 'offer'>('percent')
  const [value, setValue] = useState('')
  const total = line ? payable(line) : 1
  const [quantity, setQuantity] = useState(total)
  const [reason, setReason] = useState('')
  const [refused, setRefused] = useState(false)
  const offers = mode === 'offer'
  const save = useOrderAction<{ approval?: Approved; remove?: boolean }>(({ approval, remove }) => ({
    path: part ? `pos/bills/${part.id}/discount` : `pos/order-lines/${line!.id}/${offers ? 'offer' : 'discount'}`,
    body: remove ? { version: order.version, amount: '0' } : {
      version: order.version, reason,
      ...(offers ? { quantity } : { [mode]: value.replace(',', '.').replace(/\s/g, '') }),
      ...(approval ? { approval } : {}),
    },
  }), onClose)
  const wanting = (error: unknown) => error instanceof ApiError && error.code === 'ACCORD_REQUIS'
  const run = (approval?: Approved) => save.mutate({ approval }, { onError: (error) => { if (wanting(error)) setRefused(true) } })
  // Une autre remise peut tenir sous le plafond : l'accord ne se demande que pour celle refusée.
  const edit = (change: () => void) => { change(); setRefused(false); save.reset() }
  const ready = !!reason.trim() && (offers || !!value)
  const base = part ? amount(Number(part.total) + Number(part.discount), order.currency) : amount(line!.amount, order.currency)
  return (
    <Sheet title={part ? t('pos.discount.part', { rank: part.rank }) : t('pos.discount.line', { name: line!.name })} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (ready && !refused) run() }}>
        <div role="group" aria-label={t('pos.discount.kind')} className="tabs">
          {(part ? ['percent', 'amount'] as const : ['percent', 'amount', 'offer'] as const).map((m) => (
            <button key={m} type="button" aria-pressed={mode === m} className="tab min-h-11" onClick={() => edit(() => { setMode(m); setValue('') })}>{t(`pos.discount.modes.${m}`)}</button>
          ))}
        </div>
        <p>{t(offers ? 'pos.discount.offerHelp' : 'pos.discount.base', { amount: base })}</p>
        {mode === 'percent' && (
          <div className="flex flex-wrap gap-2">
            {['5', '10', '15', '20', '50'].map((v) => <Button key={v} className="min-h-11 min-w-14" aria-pressed={value === v} onClick={() => edit(() => setValue(v))}>{v} %</Button>)}
          </div>
        )}
        {!offers && (
          <Field label={mode === 'percent' ? t('pos.discount.percent') : t('pos.discount.amount', { currency: order.currency })} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" required
            value={value} onChange={(e) => edit(() => setValue(e.target.value))} />
        )}
        {offers && total > 1 && <Stepper value={quantity} total={total} onChange={(n) => edit(() => setQuantity(n))} />}
        <Reason base="pos.discount.reasons" names={REASONS} value={reason} onChange={setReason} />
        <ErrorMessage error={wanting(save.error) ? null : save.error} />
        {!refused && <Button type="submit" variant="primary" className="min-h-12 w-full" disabled={save.isPending || !ready}>{t(offers ? 'pos.discount.offer' : 'pos.discount.apply')}</Button>}
      </form>
      {refused && <Approval right={offers ? 'offers' : 'discounts'} ready={ready} pending={save.isPending} onAgree={run} />}
      {part && Number(part.discount) > 0 && <Button className="min-h-12 w-full" disabled={save.isPending} onClick={() => save.mutate({ remove: true })}>{t('pos.discount.remove')}</Button>}
    </Sheet>
  )
}

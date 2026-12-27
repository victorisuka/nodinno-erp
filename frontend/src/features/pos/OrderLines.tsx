import { useTranslation } from 'react-i18next'
import { Badge, Button, type Tone } from '@/components/ui'
import { amount } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import { payable } from './bills'
import type { Line, Order } from './orders'
import { useAllowed } from './server'

const STATES: Record<Line['status'], Tone> = { saisie: 'neutral', envoyee: 'info', prete: 'good', servie: 'neutral', annulee: 'critical' }

/** Les plats d'un même menu se suivent, à la place du premier. */
function together(lines: Line[]) {
  const first = new Map<string, number>()
  lines.forEach((l, i) => { if (l.menu_id && !first.has(l.menu_id)) first.set(l.menu_id, i) })
  return lines.map((line, i) => ({ line, rank: line.menu_id ? first.get(line.menu_id)! : i })).sort((a, b) => a.rank - b.rank).map((row) => row.line)
}

export function Lines({ order, busy, onEdit, onQuantity, onCancel, onWithdraw, onReduce, onRestore, onRemoveMenu }: {
  order: Order
  busy?: boolean
  onEdit?: (line: Line) => void
  onQuantity?: (line: Line, quantity: number) => void
  /** Une ligne envoyée ne se corrige plus : elle s'annule, avec un motif (V3). */
  onCancel?: (line: Line) => void
  /** Rend au client un repas compris coché par erreur. */
  onWithdraw?: (inclusion: Line['inclusions'][number]) => void
  /** Remise ou article offert, et retour au prix. */
  onReduce?: (line: Line) => void
  onRestore?: (discount: string) => void
  /** Un menu pas encore envoyé se retire entier. */
  onRemoveMenu?: (menu: string) => void
}) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  if (order.lines.length === 0) return <p className="text-neutral-600">{t('pos.order.empty')}</p>
  const rows = together(order.lines)
  return (
    <ul className="divide-y divide-neutral-200">
      {rows.map((line, index) => {
        const opensMenu = !!line.menu_id && rows[index - 1]?.menu_id !== line.menu_id
        const menuEntered = opensMenu && rows.every((l) => l.menu_id !== line.menu_id || ['saisie', 'annulee'].includes(l.status))
        const reduced = line.discount
        const about = [line.guest ? t('pos.order.guest', { number: line.guest }) : '', line.course ? t(`pos.order.courses.${line.course}`) : '',
          ...line.options.map((o) => o.name), line.note].filter(Boolean)
        const entered = line.status === 'saisie'
        const left = line.quantity - line.cancelled_quantity
        // Un menu change entier ; une ligne remisée se corrige une fois la remise retirée.
        const steps = !!onQuantity && entered && !line.menu_id && !reduced
        const cancels = !!onCancel && !entered && left > 0
        // Avant l'envoi, la ligne peut encore changer : la remise attend, sauf au comptoir payé d'abord.
        const reduces = !!onReduce && !reduced && payable(line) > 0 && (!entered || order.pay_first)
        const restores = !!onRestore && !!reduced
        const text = (
          <>
            <span className="flex justify-between gap-3"><strong className={cn(!left && 'line-through')}>{line.name}</strong><span className="whitespace-nowrap tabular-nums">{amount(line.amount, order.currency)}</span></span>
            {line.allergy && <span className="block font-semibold text-red-800">{t('pos.order.allergyOf', { text: line.allergy })}</span>}
            {!entered && <Badge tone={STATES[line.status]}>{t(`pos.order.states.${line.status}`)}</Badge>}
            {about.length > 0 && <span className="block text-sm text-neutral-600">{about.join(' · ')}</span>}
            {line.cancellations.map((c) => (
              <span key={c.id} className="block text-sm text-red-800">
                {t(c.prepared ? 'pos.voiding.lost' : 'pos.voiding.done', { count: c.quantity, reason: c.reason, name: c.requested_by_name })}
                {c.approved_by_name && ` ${t('pos.voiding.approvedBy', { name: c.approved_by_name })}`}
              </span>
            ))}
          </>
        )
        return (
          <li key={line.id} className={cn('py-2', line.menu_id && 'border-l-4 border-l-brand-100 pl-2')}>
            {opensMenu && (
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-brand-900">{line.menu_name}</span>
                {onRemoveMenu && menuEntered && <Button className="min-h-11" disabled={busy} aria-label={t('pos.removeNamed', { name: line.menu_name })} onClick={() => onRemoveMenu(line.menu_id!)}>{t('pos.remove')}</Button>}
              </div>
            )}
            <div className="flex items-start gap-2">
              <div className="flex shrink-0 items-center">
                {steps && <Button className="min-h-11 min-w-11 px-0" disabled={busy} aria-label={t('pos.order.less', { name: line.name })} onClick={() => onQuantity!(line, line.quantity - 1)}>−</Button>}
                <span className="w-8 text-center font-semibold tabular-nums">{entered ? line.quantity : left}</span>
                {steps && <Button className="min-h-11 min-w-11 px-0" disabled={busy} aria-label={t('pos.order.more', { name: line.name })} onClick={() => onQuantity!(line, line.quantity + 1)}>+</Button>}
              </div>
              <div className="min-w-0 flex-1">
                {onEdit && entered && !reduced
                  ? <button type="button" disabled={busy} aria-label={t('pos.editNamed', { name: line.name })} className="min-h-11 w-full rounded px-1 text-left hover:bg-neutral-50" onClick={() => onEdit(line)}>{text}</button>
                  : text}
                {line.inclusions.map((row) => (
                  <span key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-1 text-sm text-emerald-900">
                    {row.event_number ? t('pos.event.included', { count: row.quantity }) : t('pos.included.line', { count: row.quantity, number: row.room })}
                    {onWithdraw && allowed(row.event_number ? 'bill.charge_to_event' : 'bill.charge_to_room') && <Button className="min-h-11" disabled={busy} aria-label={t('pos.included.withdrawNamed', { name: line.name })} onClick={() => onWithdraw(row)}>{t('pos.included.withdraw')}</Button>}
                  </span>
                ))}
                {reduced && (
                  <p className="text-sm text-emerald-900">
                    {reduced.kind === 'offert' ? t('pos.discount.offered', { count: reduced.quantity, reason: reduced.reason })
                      : t('pos.discount.done', { value: reduced.percent ? `${Number(reduced.percent)} %` : amount(line.reduction, order.currency), reason: reduced.reason })}
                    {reduced.approved_by_name && ` ${t('pos.voiding.approvedBy', { name: reduced.approved_by_name })}`}
                  </p>
                )}
                {(cancels || reduces || restores) && (
                  <div className="mt-1 flex flex-wrap justify-end gap-2">
                    {restores && <Button className="min-h-11" disabled={busy} aria-label={t('pos.discount.removeNamed', { name: line.name })} onClick={() => onRestore!(reduced!.id)}>{t(reduced!.kind === 'offert' ? 'pos.included.withdraw' : 'pos.discount.remove')}</Button>}
                    {reduces && <Button className="min-h-11" disabled={busy} aria-label={t('pos.discount.line', { name: line.name })} onClick={() => onReduce!(line)}>{t('pos.discount.button')}</Button>}
                    {cancels && <Button className="min-h-11" disabled={busy} aria-label={t('pos.voiding.lineNamed', { name: line.name })} onClick={() => onCancel!(line)}>{t('pos.voiding.line')}</Button>}
                  </div>
                )}
              </div>
            </div>
          </li>
        )
      })}
    </ul>
  )
}

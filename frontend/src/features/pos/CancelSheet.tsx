import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Button, Field } from '@/components/ui'
import { useOrderAction, type Line, type Order } from './orders'
import { Approval } from './Approval'
import { useServer } from './server'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

const REASONS = ['mistake', 'changed', 'late', 'missing']

/**
 * Annuler une ligne envoyée, ou toute la commande (4.5 et 10.2) : motif, perte éventuelle, et
 * accord d'un responsable par son PIN quand la personne ne peut pas annuler seule.
 */
export function CancelSheet({ order, line, onClose, onDone }: { order: Order; line?: Line; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation()
  const server = useServer((state) => state.server)
  const left = line ? line.quantity - line.cancelled_quantity : 0
  const concerned = line ? [line] : order.lines.filter((l) => !['saisie', 'annulee'].includes(l.status))
  const sent = concerned.length > 0
  // Le poste l'a déclaré prêt : la perte est certaine, l'écran ne la discute pas.
  const surelyLost = concerned.some((l) => l.ticket_id && ['prete', 'servie'].includes(l.status))
  const [quantity, setQuantity] = useState(left)
  const [reason, setReason] = useState('')
  const [prepared, setPrepared] = useState(false)
  const cancel = useOrderAction<{ pin_id: string; pin: string } | undefined>((approval) => ({
    path: line ? `pos/order-lines/${line.id}/cancel` : `pos/orders/${order.id}/cancel`,
    body: {
      version: order.version, reason, prepared,
      ...(line ? { quantity } : {}),
      ...(approval ? { approval } : {}),
    },
  }), onDone)
  const [refused, setRefused] = useState(false)
  const run = (approval?: { pin_id: string; pin: string }) => cancel.mutate(approval, {
    onError: (error) => { if (error instanceof ApiError && error.code === 'ACCORD_REQUIS') setRefused(true) },
  })
  const needsApproval = sent && (refused || (!!server && !server.cancels_alone))
  const ready = !order.lines.length || !!reason.trim()
  const shownError = refused && cancel.error instanceof ApiError && cancel.error.code === 'ACCORD_REQUIS' ? null : cancel.error
  return (
    <Sheet title={line ? t('pos.voiding.lineTitle', { name: line.name }) : t('pos.order.cancel')} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (ready && !needsApproval) run() }}>
        {!line && <p>{t(sent ? 'pos.voiding.orderSent' : 'pos.order.cancelHelp')}</p>}
        {left > 1 && (
          <div className="flex items-center gap-3">
            <span className="font-medium">{t('pos.quantity')}</span>
            <Button className="min-h-11 min-w-11" aria-label={t('pos.order.lessOne')} disabled={quantity <= 1} onClick={() => setQuantity(quantity - 1)}>−</Button>
            <output className="w-14 text-center text-lg font-semibold tabular-nums">{t('pos.voiding.of', { count: quantity, total: left })}</output>
            <Button className="min-h-11 min-w-11" aria-label={t('pos.order.moreOne')} disabled={quantity >= left} onClick={() => setQuantity(quantity + 1)}>+</Button>
          </div>
        )}
        {order.lines.length > 0 && (
          <div className="space-y-2">
            <div role="group" aria-label={t('pos.order.reason')} className="flex flex-wrap gap-2">
              {REASONS.map((r) => {
                const text = t(`pos.voiding.reasons.${r}`)
                return <Button key={r} className="min-h-11" aria-pressed={reason === text} onClick={() => setReason(text)}>{text}</Button>
              })}
            </div>
            <Field label={t('pos.order.reason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
        )}
        {sent && (
          <label className="flex min-h-11 items-center gap-3">
            <input type="checkbox" className="size-5" checked={prepared || (surelyLost && !!line)} disabled={surelyLost && !!line} onChange={(e) => setPrepared(e.target.checked)} />
            {t('pos.voiding.prepared')}
          </label>
        )}
        <ErrorMessage error={shownError} />
        {!needsApproval && <Button type="submit" variant="danger" className="min-h-12 w-full" disabled={cancel.isPending || !ready}>{t(line ? 'pos.voiding.confirm' : 'pos.order.cancel')}</Button>}
      </form>
      {needsApproval && <Approval ready={ready} pending={cancel.isPending} onAgree={run} />}
    </Sheet>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { download } from '@/features/socle/billing'
import type { Order } from './model'

/** Ce qui reste à faire d'un achat direct : l'approuver, le soumettre de nouveau ou l'annuler. */
export function DirectActions({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [open, setOpen] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  const submit = useOrgMutation<Order>(() => ({ path: `purchasing/orders/${order.id}/submit`, here: true, body: { version: order.version } }))
  const cancel = useOrgMutation<Order, Record<string, string>>(
    ({ reason }) => ({ path: `purchasing/direct-purchases/${order.id}/cancel`, here: true, body: { version: order.version, reason } }), () => setOpen(false),
  )
  const cancelled = order.status === 'annulee'
  const paid = !order.cash
    ? t('purchasing.direct.paidOtherwise')
    : t(!cancelled ? 'purchasing.direct.paidFrom' : order.cash.returned ? 'purchasing.direct.returned' : 'purchasing.direct.notReturned', { name: order.cash.register })
  const facts = [
    [t('purchasing.orders.buyer'), order.buyer],
    [t('purchasing.direct.payment'), paid],
    [t('purchasing.direct.note'), order.internal_note],
    [t('purchasing.orders.reason'), order.closing_reason],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-4">
      {(order.status === 'en_approbation' || order.status === 'brouillon') && <p role="status">{t(order.status === 'brouillon' ? 'purchasing.direct.refusedHelp' : 'purchasing.direct.waiting')}</p>}
      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {facts.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <div className="flex flex-wrap gap-2">
        {order.can_answer && <LinkButton variant="primary" to="/a-approuver">{t('purchasing.orders.answer')}</LinkButton>}
        {order.priced && <Button onClick={() => { setFailure(null); download(`purchasing/direct-purchases/${order.id}/photo`, { organisationId, establishmentId }).catch(setFailure) }}>{t('purchasing.direct.proofOpen')}</Button>}
        {order.status === 'brouillon' && canHere('purchase_order.create') && <Button variant="primary" disabled={submit.isPending} onClick={() => submit.mutate(undefined)}>{t('purchasing.direct.submitAgain')}</Button>}
        {!cancelled && canHere('goods_receipt.reverse') && <Button aria-expanded={open} onClick={() => { cancel.reset(); setOpen(!open) }}>{t('purchasing.direct.cancel')}</Button>}
      </div>
      <ErrorMessage error={failure ?? submit.error} />
      {open && (
        <>
          <p className="text-sm text-neutral-600">{t(order.cash ? 'purchasing.direct.cancelCashHelp' : 'purchasing.direct.cancelHelp')}</p>
          <Form pending={cancel.isPending} error={cancel.error} submit={t('purchasing.direct.cancelAction')} onSubmit={cancel.mutate}>
            <Field name="reason" label={t('purchasing.orders.reasons.cancel')} maxLength={300} required autoFocus />
          </Form>
        </>
      )}
    </section>
  )
}

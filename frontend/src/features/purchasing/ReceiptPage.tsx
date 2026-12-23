import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { quantity } from '@/features/inventory/model'
import { amount, download, openPdf } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ReceiptEditor } from './ReceiptEditor'
import { RECEIPT_TONES, RETURN_TONES, figure, type Receipt, type SupplierReturn } from './model'

/** E140 : une livraison, de son contrôle à sa validation (Achats, section 7). */
export function ReceiptPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Receipt>(`purchasing/receipts/${id}`)
  const r = found.data
  const title = t('menu.purchasing.receipts')
  if (!establishmentId) return <AdminPage title={title} back="/receptions"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={r ? r.number || t('purchasing.receipts.checking') : title} back="/receptions" loading={found.isPending} error={found.error}
      subtitle={r && <>{r.supplier_name} · {canHere('purchase_order.view') ? <Link className="underline" to={`/commandes-achat/${r.order_id}`}>{r.order_number}</Link> : r.order_number} · <Badge tone={RECEIPT_TONES[r.status]}>{t(`purchasing.receipts.statuses.${r.status}`)}</Badge></>}>
      {r && (
        <>
          <Notes receipt={r} />
          <Papers receipt={r} />
          {r.status === 'en_controle' && canHere('goods_receipt.create') ? <ReceiptEditor key={r.id} receipt={r} /> : <Sheet receipt={r} />}
          {(r.returnable || r.returns.length > 0) && <Returns receipt={r} />}
          {r.status === 'validee' && !r.direct && !r.returns.some((x) => x.status === 'valide') && canHere('goods_receipt.reverse') && <Reverse receipt={r} />}
        </>
      )}
    </AdminPage>
  )
}

/** Ce qu'il faut savoir avant de valider ; rien ici ne bloque. */
function Notes({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const checking = r.status === 'en_controle'
  const notes = [
    checking && r.excess_asked && t('purchasing.receipts.excessAsked'),
    checking && r.supplier_blocked && t('purchasing.receipts.supplierBlocked', { name: r.supplier_name }),
    ...r.same_note.map((s) => t('purchasing.receipts.sameNote', { number: s.number || t('purchasing.receipts.checking'), date: s.received_on })),
    r.direct ? t('purchasing.direct.receiptNote') : r.by_buyer && t(checking ? 'purchasing.receipts.ownOrder' : 'purchasing.receipts.byBuyer'),
  ].filter((note): note is string => !!note)
  if (notes.length === 0) return null
  return <ul role="status" className="space-y-1 rounded border border-amber-400 bg-amber-50 p-3">{notes.map((note) => <li key={note}>{note}</li>)}</ul>
}

function Papers({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  // Le reçu d'un achat direct porte les prix.
  const photo = r.photo_type && (!r.direct || canHere('supplier_price.view'))
  const context = { organisationId, establishmentId }
  const [error, setError] = useState<unknown>(null)
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => { setError(null); openPdf(`purchasing/receipts/${r.id}/pdf`, context).catch(setError) }}>{t(r.number ? 'purchasing.receipts.pdf' : 'purchasing.receipts.draftPdf')}</Button>
        {photo && <Button onClick={() => { setError(null); download(`purchasing/receipts/${r.id}/photo`, context).catch(setError) }}>{t(r.direct ? 'purchasing.direct.proofOpen' : 'purchasing.receipts.photoOpen')}</Button>}
      </div>
      <ErrorMessage error={error} />
    </div>
  )
}

function Sheet({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
  const facts = [
    [t('purchasing.receipts.receivedOn'), showDates(r.received_on)],
    [t('purchasing.receipts.deliveryNote'), r.delivery_note],
    [t('purchasing.receipts.validatedBy'), r.validated_at && `${r.validated_by}, ${moment(r.validated_at)}`],
    [t('purchasing.receipts.excessReason'), r.excess_reason],
    [t('purchasing.receipts.reversedBy'), r.reversed_at && `${r.reversed_by}, ${moment(r.reversed_at)}`],
    [t('purchasing.orders.reason'), r.reversal_reason],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-4">
      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {facts.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <ul className="divide-y">
        {r.lines.map((l, i) => {
          const stockUnit = l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : ''
          const unit = l.unit || stockUnit
          return (
            <li key={i} className="flex flex-wrap items-start justify-between gap-3 py-3">
              <div>
                <p><strong>{l.label}</strong></p>
                <p className="text-sm text-neutral-600">
                  {l.delivered === null ? t('purchasing.receipts.notCounted') : [
                    t('purchasing.receipts.acceptedCount', { quantity: quantity(l.accepted, unit) }),
                    Number(l.refused) > 0 && t('purchasing.receipts.refusedCount', { quantity: quantity(l.refused, unit), reason: l.refusal_reason ? t(`purchasing.receipts.refusals.${l.refusal_reason}`) : '?' }),
                    l.unit && stockUnit && Number(l.factor) !== 1 && t('purchasing.pack', { unit: l.unit, factor: quantity(l.factor, stockUnit) }),
                    l.warehouse_name,
                    l.lot && t('purchasing.receipts.lotNumber', { lot: l.lot }),
                    l.expires_on && t('purchasing.receipts.expires', { date: l.expires_on }),
                    l.temperature !== null && t('purchasing.receipts.degrees', { value: quantity(l.temperature) }),
                  ].filter(Boolean).join(' · ')}
                </p>
                {l.unit_cost !== null && <p className="text-sm text-neutral-600">{t('purchasing.receipts.unitCost', { price: figure(l.unit_cost), currency: r.base_currency, unit: stockUnit || unit || t('purchasing.receipts.one') })}</p>}
              </div>
              {l.value !== null && <span className="tabular-nums">{amount(l.value, r.base_currency)}</span>}
            </li>
          )
        })}
      </ul>
      {r.value !== null && <p className="text-right"><strong className="tabular-nums">{t('purchasing.receipts.total', { value: amount(r.value, r.base_currency) })}</strong></p>}
    </section>
  )
}

/** Ce qui est reparti chez le fournisseur ; un retour part toujours d'ici (RG-RET-01). */
function Returns({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  // Le même numéro d'envoi d'un essai à l'autre : un seul retour.
  const [operation_id] = useState(() => crypto.randomUUID())
  const start = useOrgMutation<SupplierReturn>(() => ({ path: 'purchasing/returns', here: true, body: { receipt_id: r.id, operation_id } }), (made) => navigate(`/retours-fournisseurs/${made.id}`))
  const starts = r.returnable && canHere('supplier_return.create')
  if (!starts && r.returns.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle action={starts && <Button disabled={start.isPending} onClick={() => start.mutate(undefined)}>{t('purchasing.returns.start')}</Button>}>{t('purchasing.returns.ofReceipt')}</CardTitle>
      <ErrorMessage error={start.error} />
      {r.returns.length === 0 ? <p>{t('purchasing.returns.noneHere')}</p> : (
        <ul className="divide-y">
          {r.returns.map((x) => {
            const name = x.number || t('purchasing.returns.draft')
            return (
              <li key={x.id} className="flex flex-wrap items-center gap-2 py-2">
                {canHere('supplier_return.view') ? <Link className="underline" to={`/retours-fournisseurs/${x.id}`}>{name}</Link> : name} · {showDates(x.returned_on)}
                <Badge tone={RETURN_TONES[x.status]}>{t(`purchasing.returns.statuses.${x.status}`)}</Badge>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function Reverse({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const reverse = useOrgMutation<Receipt, Record<string, string>>(({ reason }) => ({ path: `purchasing/receipts/${r.id}/reverse`, here: true, body: { version: r.version, reason } }))
  return (
    <section className="space-y-3">
      <CardTitle action={<Button aria-expanded={open} onClick={() => setOpen(!open)}>{t(open ? 'common.cancel' : 'purchasing.receipts.reverse')}</Button>}>{t('purchasing.receipts.mistake')}</CardTitle>
      {open && (
        <>
          <p className="text-sm text-neutral-600">{t('purchasing.receipts.reverseHelp')}</p>
          <Form pending={reverse.isPending} error={reverse.error} submit={t('purchasing.receipts.reverseAction')} onSubmit={reverse.mutate}>
            <Field name="reason" label={t('purchasing.receipts.reverseReason')} maxLength={300} required autoFocus />
          </Form>
        </>
      )}
    </section>
  )
}

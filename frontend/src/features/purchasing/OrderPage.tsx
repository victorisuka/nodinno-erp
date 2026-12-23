import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { quantity } from '@/features/inventory/model'
import { amount, openPdf } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { OrderEditor } from './OrderEditor'
import { DirectActions } from './DirectActions'
import { OrderAnswers, OrderSheet, OrderStatus } from './OrderSheet'
import { CHANNELS, INVOICE_TONES, PROGRESS_TONES, RECEIPT_TONES, figure, useReceive, type Order } from './model'

type Panel = 'send' | 'chase' | 'confirm' | 'details' | 'close' | 'cancel'

/** E138 : une commande, ses versions, son circuit et ses envois (Achats, section 5). */
export function OrderPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Order>(`purchasing/orders/${id}`)
  const order = found.data
  const title = t('menu.purchasing.orders')
  if (!establishmentId) return <AdminPage title={title} back="/commandes-achat"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={order ? order.number || t('purchasing.orders.draft') : title} back="/commandes-achat" loading={found.isPending} error={found.error}
      subtitle={order && <><Link className="underline" to={`/fournisseurs/${order.supplier_id}`}>{order.supplier_name}</Link> · <OrderStatus order={order} />{order.direct && <> <Badge>{t('purchasing.direct.title')}</Badge></>}</>}>
      {order && <Content key={order.id} order={order} />}
    </AdminPage>
  )
}

function Content({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [shown, setShown] = useState<number | null>(null)
  const submit = useOrgMutation<Order, number>((version) => ({ path: `purchasing/orders/${order.id}/submit`, body: { version }, here: true }))
  const open = order.versions.find((v) => v.status === 'brouillon' || v.status === 'en_approbation')
  const main = open ?? order.versions.find((v) => v.status === 'en_vigueur') ?? order.versions[0]
  const version = order.versions.find((v) => v.number === shown) ?? main
  const editable = !order.direct && version.status === 'brouillon' && canHere('purchase_order.edit') && order.priced
  // Rouverte après un refus ou un renvoi : la raison se lit avant de corriger.
  const reply = open?.status === 'brouillon' ? order.answers.find((a) => a.version === open.number && a.comment) : undefined
  return (
    <>
      {order.direct ? <DirectActions order={order} /> : <Actions order={order} />}
      {reply && <p role="status" className="rounded border border-amber-400 bg-amber-50 p-3">{t(`purchasing.orders.reply.${reply.outcome}`, { name: reply.person, comment: reply.comment })}</p>}
      {open && order.versions.some((v) => v.status === 'en_vigueur') && <p role="status">{t(open.status === 'brouillon' ? 'purchasing.orders.preparing' : 'purchasing.orders.waiting', { number: open.number })}</p>}
      <Origins order={order} />
      <Notes order={order} />
      {order.versions.length > 1 && (
        <div className="flex flex-wrap gap-2">
          {order.versions.map((v) => (
            <Button key={v.number} aria-pressed={v === version} variant={v === version ? 'primary' : 'secondary'} onClick={() => setShown(v.number)}>
              {t('purchasing.orders.version', { number: v.number })} · {t(`purchasing.orders.versionStatuses.${v.status}`)}
            </Button>
          ))}
        </div>
      )}
      {editable
        ? <OrderEditor key={order.version} order={order} version={version} submitting={submit.isPending} submitError={submit.error} onSubmit={canHere('purchase_order.create') ? submit.mutate : undefined} />
        : <OrderSheet order={order} version={version} />}
      <Receipts order={order} />
      <Invoices order={order} />
      <OrderAnswers order={order} />
    </>
  )
}

/** Demandes que cette commande sert, une fois chacune. */
function Origins({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const rows = order.requests.filter((r, i) => order.requests.findIndex((x) => x.request_id === r.request_id) === i)
  if (rows.length === 0) return null
  return (
    <section className="space-y-2">
      <CardTitle>{t('purchasing.requests.origins')}</CardTitle>
      <ul className="space-y-1">
        {rows.map((r) => (
          <li key={r.request_id} className="flex flex-wrap items-center gap-2">
            {canHere('purchase_request.view') ? <Link className="underline" to={`/demandes-achat/${r.request_id}`}>{r.number}</Link> : r.number}
            <span>{r.department} · {t('purchasing.requests.neededFor', { date: showDates(r.needed_on) })}</span>
            {r.urgent && <Badge tone="critical">{t('purchasing.requests.urgent')}</Badge>}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Factures reçues pour cette commande, à part de ses livraisons (décision A5). */
function Invoices({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  if (order.invoices.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone={PROGRESS_TONES[order.invoiced]}>{t(`purchasing.orders.invoiced.${order.invoiced}`)}</Badge>}>{t('purchasing.orders.invoiced.title')}</CardTitle>
      <ul className="divide-y">
        {order.invoices.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-2 py-3">
            {canHere('supplier_invoice.view') ? <Link className="underline" to={`/factures-fournisseurs/${i.id}`}>{i.number}</Link> : i.number}
            <span>{showDates(i.invoiced_on)}</span> <Badge tone={INVOICE_TONES[i.status]}>{t(`purchasing.invoices.statuses.${i.status}`)}</Badge>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Livraisons déjà reçues ou en contrôle, et où en est la commande (décision A5). */
function Receipts({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  if (order.receipts.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone={PROGRESS_TONES[order.received]}>{t(`purchasing.receipts.progress.${order.received}`)}</Badge>}>{t('purchasing.receipts.made')}</CardTitle>
      <ul className="divide-y">
        {order.receipts.map((r) => {
          const name = r.number || t('purchasing.receipts.checking')
          return (
            <li key={r.id} className="flex flex-wrap items-center gap-2 py-3">
              {canHere('goods_receipt.view') ? <Link className="underline" to={`/receptions/${r.id}`}>{name}</Link> : name}
              <span>{showDates(r.received_on)}</span> <Badge tone={RECEIPT_TONES[r.status]}>{t(`purchasing.receipts.statuses.${r.status}`)}</Badge>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** Alertes et différences : elles informent l'acheteur et l'approbateur, sans bloquer. */
function Notes({ order }: { order: Order }) {
  const { t } = useTranslation()
  return (
    <>
      {order.alerts.length > 0 && (
        <section className="space-y-2">
          <CardTitle>{t('purchasing.orders.alerts')}</CardTitle>
          <ul className="space-y-1">
            {order.alerts.map((a, i) => (
              <li key={i}>{t(`purchasing.orders.alertKinds.${a.code}`, {
                name: a.label, count: a.count,
                value: a.currency ? amount(a.value, a.currency) : a.code === 'prix_convenu' ? `${figure(a.value)} ${order.currency}` : quantity(a.value),
              })}</li>
            ))}
          </ul>
        </section>
      )}
      {order.changes.length > 0 && (
        <section className="space-y-2">
          <CardTitle>{t('purchasing.orders.changes')}</CardTitle>
          <ul className="space-y-1">
            {order.changes.map((c, i) => {
              const side = (count?: string | null, price?: string | null) => [count && quantity(count), price && `${figure(price)} ${order.currency}`].filter(Boolean).join(' × ')
              const details = (c.details ?? []).map((d) => t(`purchasing.orders.changeDetails.${d}`)).join(', ')
              const text = c.kind === 'modifiee' && !c.quantity_after
                ? t('purchasing.orders.changedDetails', { name: c.label, details })
                : t(`purchasing.orders.changeKinds.${c.kind}`, { name: c.label, before: side(c.quantity_before, c.price_before), after: side(c.quantity_after, c.price_after) })
                  + (details && ` ${t('purchasing.orders.alsoChanged', { details })}`)
              return <li key={i}>{text}</li>
            })}
          </ul>
        </section>
      )}
    </>
  )
}

function Actions({ order }: { order: Order }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [panel, setPanel] = useState<Panel | null>(null)
  const [pdfError, setPdfError] = useState<unknown>(null)
  const path = `purchasing/orders/${order.id}`
  const receive = useReceive()
  const act = useOrgMutation<Order, { name: string; body?: Record<string, unknown> }>(
    ({ name, body }) => ({ path: `${path}/${name}`, here: true, body: { version: order.version, ...body } }), () => setPanel(null),
  )
  const drop = useOrgMutation(() => ({ path: `${path}/revise`, method: 'DELETE', here: true }))
  const erase = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/commandes-achat'))
  const live = order.status === 'approuvee' || order.status === 'envoyee'
  const open = order.versions.find((v) => v.status === 'brouillon' || v.status === 'en_approbation')
  const ended = order.status === 'soldee' || order.status === 'annulee'
  const checking = order.receipts.find((r) => r.status === 'en_controle')
  const busy = receive.isPending || act.isPending || drop.isPending || erase.isPending
  const buttons: [Panel, boolean][] = [
    ['send', canHere('purchase_order.send') && (live || order.notice_due)],
    ['chase', canHere('purchase_order.send') && order.chasable],
    ['confirm', canHere('purchase_order.edit') && live],
    ['details', canHere('purchase_order.edit') && !ended],
    ['close', canHere('purchase_order.close') && (order.status === 'envoyee' || (order.status === 'approuvee' && order.received !== 'aucune')) && !open],
    ['cancel', canHere('purchase_order.cancel') && !ended && order.number !== '' && order.received === 'aucune'],
  ]
  const label = (name: Panel) => t(name === 'send' && order.notice_due ? 'purchasing.orders.sendNotice' : `purchasing.orders.actions.${name}`)
  const contact = [order.contact_name, order.contact_phone, order.contact_email].filter(Boolean).join(' · ')
  return (
    <section className="space-y-4">
      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {[
          [t('purchasing.orders.buyer'), order.buyer],
          [t('purchasing.orders.contact'), contact],
          [t('purchasing.orders.promisedOn'), order.promised_on && [showDates(order.promised_on), order.first_promised_on !== order.promised_on && t('purchasing.orders.firstPromise', { date: order.first_promised_on })].filter(Boolean).join(' ')],
          [t('purchasing.orders.supplierReference'), order.supplier_reference],
          [t('purchasing.orders.internalNote'), order.internal_note],
          [t('purchasing.orders.reason'), order.closing_reason],
        ].filter(([, value]) => value).map(([name, value]) => <div key={String(name)}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
      </dl>
      {order.notice_due && <p role="status">{t('purchasing.orders.noticeDue')}</p>}
      <div className="flex flex-wrap gap-2">
        {order.can_answer && <LinkButton variant="primary" to="/a-approuver">{t('purchasing.orders.answer')}</LinkButton>}
        {live && canHere('goods_receipt.create') && (checking
          ? <LinkButton variant="primary" to={`/receptions/${checking.id}`}>{t('purchasing.receipts.resume')}</LinkButton>
          : <Button variant={order.status === 'envoyee' ? 'primary' : 'secondary'} disabled={busy} onClick={() => receive.mutate(order.id)}>{t('purchasing.receipts.receive')}</Button>)}
        {order.priced && <Button onClick={() => { setPdfError(null); openPdf(`${path}/pdf`, { organisationId, establishmentId }).catch(setPdfError) }}>{t('purchasing.orders.pdf')}</Button>}
        {buttons.filter(([, allowed]) => allowed).map(([name]) => (
          <Button key={name} variant={name === 'send' && (order.status === 'approuvee' || order.notice_due) ? 'primary' : 'secondary'} aria-expanded={panel === name} onClick={() => { act.reset(); setPanel(panel === name ? null : name) }}>{label(name)}</Button>
        ))}
        {live && !open && order.priced && canHere('purchase_order.edit') && <Button disabled={busy} onClick={() => act.mutate({ name: 'revise' })}>{t('purchasing.orders.revise')}</Button>}
        {live && open && canHere('purchase_order.edit') && <Button disabled={busy} onClick={() => window.confirm(t('purchasing.orders.confirmDrop')) && drop.mutate(undefined)}>{t('purchasing.orders.drop')}</Button>}
        {order.status === 'brouillon' && !order.number && canHere('purchase_order.edit') && (
          <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.orders.confirmDelete')) && erase.mutate(undefined)}>{t('purchasing.orders.delete')}</Button>
        )}
      </div>
      <ErrorMessage error={pdfError ?? receive.error ?? drop.error ?? erase.error ?? (panel ? null : act.error)} />
      {panel && <ActionForm key={panel} order={order} panel={panel} submit={label(panel)} pending={act.isPending} error={act.error} onSubmit={(body) => act.mutate({ name: panel, body })} />}
    </section>
  )
}

function ActionForm({ order, panel, submit, pending, error, onSubmit }: {
  order: Order; panel: Panel; submit: string; pending: boolean; error: unknown; onSubmit: (body: Record<string, unknown>) => void
}) {
  const { t } = useTranslation()
  const [channel, setChannel] = useState<string>('email')
  if (panel === 'send' || panel === 'chase') {
    return (
      <Form pending={pending} error={error} submit={submit} onSubmit={(v) => onSubmit({ channel, ...(channel === 'email' ? { email: v.email, message: v.message } : { sent_on: v.sent_on || null }) })}>
        <Select label={t('purchasing.orders.channel')} value={channel} onChange={(e) => setChannel(e.target.value)}>
          {CHANNELS.map((c) => <option key={c} value={c}>{t(`purchasing.orders.channels.${c}`)}</option>)}
        </Select>
        {channel === 'email' ? (
          <>
            {panel === 'chase' && <p className="text-sm text-neutral-600">{t('purchasing.orders.chaseHelp', { number: order.number })}</p>}
            <Field name="email" type="email" label={t('purchasing.email')} defaultValue={order.contact_email} required />
            <Field name="message" label={t('purchasing.orders.message')} maxLength={1000} />
          </>
        ) : (
          <>
            <p className="text-sm text-neutral-600">{t('purchasing.orders.otherChannel')}</p>
            <Field name="sent_on" type="date" label={t('purchasing.orders.sentOn')} />
          </>
        )}
      </Form>
    )
  }
  return (
    <Form pending={pending} error={error} submit={panel === 'details' || panel === 'confirm' ? t('purchasing.save') : submit} onSubmit={onSubmit}>
      {panel === 'confirm' && (
        <>
          <Field name="promised_on" type="date" label={t('purchasing.orders.promisedOn')} defaultValue={order.promised_on ?? ''} required />
          <Field name="supplier_reference" label={t('purchasing.orders.supplierReference')} defaultValue={order.supplier_reference} maxLength={60} />
        </>
      )}
      {panel === 'details' && (
        <>
          <Field name="contact_name" label={t('purchasing.contactName')} defaultValue={order.contact_name} maxLength={100} />
          <Field name="contact_phone" type="tel" label={t('purchasing.phone')} defaultValue={order.contact_phone} maxLength={30} />
          <Field name="contact_email" type="email" label={t('purchasing.email')} defaultValue={order.contact_email} />
          <Field name="internal_note" label={t('purchasing.orders.internalNoteHelp')} defaultValue={order.internal_note} maxLength={1000} />
        </>
      )}
      {(panel === 'close' || panel === 'cancel') && <Field name="reason" label={t(`purchasing.orders.reasons.${panel}`)} maxLength={300} required autoFocus />}
    </Form>
  )
}

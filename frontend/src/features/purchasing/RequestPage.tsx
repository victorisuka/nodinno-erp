import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { amount, download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { RequestEditor } from './RequestEditor'
import { REQUEST_TONES, figure, optional, useRequestSetup, type PurchaseRequest, type RequestLine } from './model'

/** Nouvelle demande d'un service. */
export function NewRequestPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const setup = useRequestSetup()
  return (
    <AdminPage title={t('purchasing.requests.new')} back="/demandes-achat" loading={!!establishmentId && setup.isPending} error={setup.error}>
      {!establishmentId ? <p>{t('context.chooseEstablishment')}</p> : setup.data && <RequestEditor setup={setup.data} />}
    </AdminPage>
  )
}

/** Une demande : sa saisie, la réponse du responsable, puis le suivi de chaque ligne (4.3 et 4.4). */
export function RequestPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<PurchaseRequest>(`purchasing/requests/${id}`)
  const request = found.data
  const editable = request?.status === 'brouillon' && request.mine && canHere('purchase_request.create')
  const setup = useRequestSetup(editable)
  const refusal = (useLocation().state as { refusal?: string } | null)?.refusal
  const title = t('menu.purchasing.requests')
  if (!establishmentId) return <AdminPage title={title} back="/demandes-achat"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={request ? request.number || t('purchasing.requests.draft') : title} back="/demandes-achat" loading={found.isPending || (editable && setup.isPending)} error={found.error ?? setup.error}
      subtitle={request && <>{request.department} · <Badge tone={REQUEST_TONES[request.status]}>{t(`purchasing.requests.statuses.${request.status}`)}</Badge>{request.urgent && <> <Badge tone="critical">{t('purchasing.requests.urgent')}</Badge></>}</>}>
      {request && (
        <>
          {refusal && editable && <p role="alert" className="rounded border border-red-300 bg-red-50 p-3">{refusal}</p>}
          {editable && request.reason && <p role="status" className="rounded border border-amber-400 bg-amber-50 p-3">{t('purchasing.requests.returnedBy', { name: request.decided_by, reason: request.reason })}</p>}
          <Actions request={request} editable={editable} />
          {editable ? setup.data && <RequestEditor key={request.version} setup={setup.data} request={request} /> : <Sheet key={request.version} request={request} />}
          <Files request={request} editable={editable} />
        </>
      )}
    </AdminPage>
  )
}

function Actions({ request, editable }: { request: PurchaseRequest; editable: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [cancelling, setCancelling] = useState(false)
  const path = `purchasing/requests/${request.id}`
  const cancel = useOrgMutation<PurchaseRequest, Record<string, string>>(({ reason }) => ({ path: `${path}/cancel`, here: true, body: { version: request.version, reason } }), () => setCancelling(false))
  const erase = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/demandes-achat'))
  const copy = useOrgMutation<PurchaseRequest>(() => ({ path: `${path}/duplicate`, here: true }), (made) => navigate(`/demandes-achat/${made.id}`))
  const busy = cancel.isPending || erase.isPending || copy.isPending
  const partly = request.status === 'en_commande'
  return (
    <section className="space-y-4">
      {!editable && (
        <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          {[
            [t('purchasing.requests.requestedBy'), request.requested_by],
            [t('purchasing.requests.neededOn'), request.needed_on && showDates(request.needed_on)],
            [t('purchasing.requests.warehouse'), request.warehouse],
            [t('purchasing.requests.urgencyReason'), request.urgency_reason],
            [t('purchasing.requests.note'), request.note],
            [t('purchasing.requests.estimateTotal'), request.estimate && amount(request.estimate, request.currency)],
            [t('purchasing.requests.decidedBy'), request.decided_by],
            [t('purchasing.requests.reason'), request.reason],
          ].filter(([, value]) => value).map(([name, value]) => <div key={String(name)}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
        </dl>
      )}
      <div className="flex flex-wrap gap-2">
        {canHere('purchase_request.create') && request.number && <Button disabled={busy} onClick={() => copy.mutate(undefined)}>{t('purchasing.requests.duplicate')}</Button>}
        {canHere('purchase_request.cancel') && request.cancellable && <Button aria-expanded={cancelling} onClick={() => setCancelling(!cancelling)}>{t(partly ? 'purchasing.requests.cancelRest' : 'purchasing.requests.cancel')}</Button>}
        {editable && !request.number && <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.requests.confirmDelete')) && erase.mutate(undefined)}>{t('purchasing.requests.delete')}</Button>}
      </div>
      <ErrorMessage error={erase.error ?? copy.error} />
      {cancelling && (
        <Form pending={cancel.isPending} error={cancel.error} submit={t(partly ? 'purchasing.requests.cancelRest' : 'purchasing.requests.cancel')} onSubmit={cancel.mutate}>
          {partly && <p className="text-sm text-neutral-600">{t('purchasing.requests.cancelRestHelp')}</p>}
          <Field name="reason" label={t('purchasing.requests.cancelReason')} maxLength={300} required autoFocus />
        </Form>
      )}
    </section>
  )
}

function Sheet({ request }: { request: PurchaseRequest }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [granted, setGranted] = useState<Record<string, string>>(() => Object.fromEntries(request.lines.map((l) => [l.id, plain(l.quantity)])))
  const [saying, setSaying] = useState<'reject' | 'return' | null>(null)
  const answer = useOrgMutation<PurchaseRequest | undefined, { name: string; body?: Record<string, unknown> }>(
    ({ name, body }) => ({ path: `purchasing/requests/${request.id}/${name}`, here: true, body: { version: request.version, ...body } }),
    // Renvoyée, elle redevient le brouillon de son auteur : on ne la voit plus.
    (made) => { if (!made) navigate('/demandes-achat') },
  )
  const answering = request.can_answer
  const approve = () => answer.mutate({ name: 'approve', body: { lines: request.lines.filter((l) => Number(optional(granted[l.id]) ?? 0) !== Number(l.quantity)).map((l) => ({ id: l.id, quantity: optional(granted[l.id]) ?? '0' })) } })
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (!saying) approve() }}>
      <CardTitle>{t('purchasing.requests.lines')}</CardTitle>
      {answering && <p className="text-sm text-neutral-600">{t('purchasing.requests.answerHelp')}</p>}
      <ul className="divide-y">
        {request.lines.map((l) => (
          <li key={l.id} className="space-y-2 py-4">
            <LineFacts request={request} line={l} />
            {answering && (
              <Field className="max-w-60" inputMode="decimal" pattern={NUMBER} label={t('purchasing.requests.granted', { name: l.label })} value={granted[l.id]} required onChange={(e) => setGranted({ ...granted, [l.id]: e.target.value })} />
            )}
          </li>
        ))}
      </ul>
      {answering && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={answer.isPending}>{t('purchasing.requests.approve')}</Button>
            {(['return', 'reject'] as const).map((name) => <Button key={name} aria-expanded={saying === name} onClick={() => { answer.reset(); setSaying(saying === name ? null : name) }}>{t(`purchasing.requests.${name}`)}</Button>)}
          </div>
          <ErrorMessage error={answer.error} />
        </div>
      )}
      {answering && saying && <Reason key={saying} name={saying} pending={answer.isPending} onSend={(reason) => answer.mutate({ name: saying, body: { reason } })} />}
    </form>
  )
}

function Reason({ name, pending, onSend }: { name: 'reject' | 'return'; pending: boolean; onSend: (reason: string) => void }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  return (
    <div className="flex flex-wrap items-end gap-3">
      <Field label={t(`purchasing.requests.reasons.${name}`)} value={reason} maxLength={300} autoFocus onChange={(e) => setReason(e.target.value)} />
      <Button variant={name === 'reject' ? 'danger' : 'primary'} disabled={pending || !reason.trim()} onClick={() => onSend(reason)}>{t(`purchasing.requests.confirm.${name}`)}</Button>
    </div>
  )
}

function LineFacts({ request, line }: { request: PurchaseRequest; line: RequestLine }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const stockUnit = line.stock_unit ? t(`inventory.units.${line.stock_unit}`) : ''
  const unit = line.unit || stockUnit
  const granted = line.approved_quantity
  const some = (value: string) => Number(value) > 0
  const facts = [
    granted !== null && Number(granted) < Number(line.quantity) && (some(granted) ? t('purchasing.requests.approved', { value: quantity(granted, unit) }) : t('purchasing.requests.removed')),
    some(line.ordered) && t('purchasing.requests.ordered', { value: quantity(line.ordered, unit) }),
    some(line.received) && t('purchasing.requests.received', { value: quantity(line.received, unit) }),
    some(line.dropped) && t('purchasing.requests.dropped', { value: quantity(line.dropped, unit) }),
    line.estimated_price && t('purchasing.requests.estimated', { value: `${figure(line.estimated_price)} ${request.currency}`, unit: unit || t('purchasing.receipts.one') }),
  ].filter(Boolean)
  const marks = request.status === 'soumise' && line.stock !== null ? [
    t('purchasing.requests.stock', { value: quantity(line.stock, stockUnit) }),
    line.threshold !== null && t('purchasing.requests.threshold', { value: quantity(line.threshold, stockUnit) }),
    line.incoming !== null && some(line.incoming) && t('purchasing.requests.incoming', { value: quantity(line.incoming, stockUnit) }),
  ].filter(Boolean) : []
  return (
    <div className="space-y-1">
      <p><strong>{line.label}</strong> · {quantity(line.quantity, unit)}{line.unit && Number(line.factor) !== 1 && <span className="text-sm text-neutral-600"> ({t('purchasing.pack', { unit: line.unit, factor: quantity(line.factor, stockUnit) })})</span>}</p>
      {facts.length > 0 && <p className="text-sm">{facts.join(' · ')}</p>}
      {marks.length > 0 && <p className="text-sm text-neutral-600">{marks.join(' · ')}</p>}
      {line.short_notice && request.status === 'soumise' && <p className="text-sm font-semibold">{t('purchasing.requests.tooSoon')}</p>}
      {line.orders.map((o) => (
        <p key={o.id} className="flex flex-wrap items-center gap-2 text-sm">
          {canHere('purchase_order.view') ? <Link className="underline" to={`/commandes-achat/${o.id}`}>{o.number || t('purchasing.requests.preparing')}</Link> : o.number || t('purchasing.requests.preparing')}
          <span>{t(`purchasing.orders.statuses.${o.status}`)}</span>
          {o.promised_on && <span>{t('purchasing.orders.promisedFor', { date: showDates(o.promised_on) })}</span>}
        </p>
      ))}
    </div>
  )
}

function Files({ request, editable }: { request: PurchaseRequest; editable: boolean }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { organisationId, establishmentId } = useOrganisation()
  const context = { organisationId, establishmentId }
  const [error, setError] = useState<unknown>(null)
  const [added, setAdded] = useState(0)
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
  const add = useMutation({
    mutationFn: (form: FormData) => upload<PurchaseRequest>(`purchasing/requests/${request.id}/files`, context, form),
    onSuccess: async () => { setAdded(added + 1); await refresh() },
  })
  const remove = useOrgMutation<PurchaseRequest, string>((id) => ({ path: `purchasing/request-files/${id}`, method: 'DELETE', here: true }))
  if (!editable && request.files.length === 0) return null
  return (
    <section className="space-y-4">
      <CardTitle>{t('purchasing.requests.files')}</CardTitle>
      <ul className="divide-y">
        {request.files.map((f) => (
          <li key={f.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <span>{f.name}</span>
            <span className="flex gap-2">
              <Button aria-label={t('purchasing.downloadNamed', { name: f.name })} onClick={() => { setError(null); download(`purchasing/request-files/${f.id}`, context).catch(setError) }}>{t('purchasing.download')}</Button>
              {editable && <Button aria-label={t('purchasing.removeNamed', { name: f.name })} disabled={remove.isPending} onClick={() => remove.mutate(f.id)}>{t('purchasing.remove')}</Button>}
            </span>
          </li>
        ))}
      </ul>
      <ErrorMessage error={error ?? remove.error} />
      {editable && (
        <>
          <p className="text-sm text-neutral-600">{t('purchasing.requests.filesHelp')}</p>
          <form key={added} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
            <Field name="name" label={t('purchasing.documentName')} maxLength={100} required />
            <Field name="file" type="file" accept="image/jpeg,image/png,application/pdf" label={t('purchasing.file')} required />
            <Button type="submit" variant="secondary" disabled={add.isPending}>{t('purchasing.addDocument')}</Button>
          </form>
          <ErrorMessage error={add.error} />
        </>
      )}
    </section>
  )
}

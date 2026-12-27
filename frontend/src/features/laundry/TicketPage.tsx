import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { FileButton, Picture } from '@/features/maintenance/shared'
import { amount, openPdf } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { LinesEditor, TicketForm } from './TicketForm'
import { TicketMarks } from './TicketsPage'
import { bodyOf, decimal, isLive, linesOf, localTime, moment, pieces, totalOf, type LaundryTicket, type TicketLine } from './model'
import { LinenPage, ReasonAction } from './shared'

type Claim = LaundryTicket['claims'][number]
type Props = { ticket: LaundryTicket }

function useStep(ticket: LaundryTicket, step: string, body: () => object, onDone?: () => void) {
  return useOrgMutation<LaundryTicket>(() => ({ path: `laundry/tickets/${ticket.id}/${step}`, here: true, body: { version: ticket.version, ...body() } }), onDone)
}

/** Un ticket : confirmer, traiter, facturer, rendre, et régler une réclamation (E195). */
export function LaundryTicketPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [failure, setFailure] = useState<Error | null>(null)
  const query = useHereQuery<LaundryTicket>(`laundry/tickets/${id}`)
  const ticket = query.data
  const print = (what: string) => { setFailure(null); openPdf(`laundry/tickets/${id}/${what}`, { organisationId, establishmentId }).catch(setFailure) }
  const [create, handOver, adjust] = (['create', 'hand_over', 'adjust'] as const).map((p) => canHere(`laundry_ticket.${p}`))
  const settled = ticket && ['pret', 'en_litige'].includes(ticket.status) && ticket.claims.every((c) => c.outcome)
  const washing = ticket && ['confirme', 'en_traitement', 'pret', 'en_litige'].includes(ticket.status)
  return (
    <LinenPage back="/linge/tickets" title={ticket ? [ticket.number, ticket.room && t('laundry.tickets.room', { room: ticket.room })].filter(Boolean).join(' · ') : t('menu.laundry.tickets')} loading={query.isPending} error={query.error}
      actions={ticket && ticket.status !== 'annule' && <>{handOver && <Button onClick={() => print('slip')}>{t('laundry.tickets.slip')}</Button>}<Button onClick={() => print('labels')}>{t('laundry.tickets.labels')}</Button></>}>
      <ErrorMessage error={failure} />
      {ticket && (
        <>
          <Facts ticket={ticket} />
          {ticket.status === 'depose' && create ? <Deposit key={ticket.version} ticket={ticket} /> : <Content ticket={ticket} />}
          {ticket.status === 'confirme' && create && <Start ticket={ticket} />}
          {ticket.status === 'en_traitement' && create && <Ready ticket={ticket} />}
          {washing && handOver && ticket.settlement === 'direct' && !ticket.invoice && Number(ticket.total) > 0 && <Bill ticket={ticket} />}
          {ticket.claims.length > 0 && <Claims ticket={ticket} adjust={adjust} />}
          {settled && handOver && <HandOver key={ticket.version} ticket={ticket} adjust={adjust} />}
          <Photos ticket={ticket} editable={create && isLive(ticket)} />
          {washing && (
            <section className="flex flex-wrap gap-3">
              {create && ticket.status !== 'confirme' && <Folded label={t('laundry.tickets.claim')}>{(close) => <Declare ticket={ticket} onDone={close} />}</Folded>}
              {create && ['confirme', 'en_traitement'].includes(ticket.status) && <Folded label={t('laundry.tickets.changePromise')}>{(close) => <PromiseForm ticket={ticket} onDone={close} />}</Folded>}
              {handOver && ticket.departure && <Folded label={t('laundry.tickets.leaving')}>{(close) => <Leaving ticket={ticket} onDone={close} />}</Folded>}
              {adjust && !ticket.invoice && ticket.claims.length === 0 && <Folded label={t('laundry.tickets.correct')}>{(close) => <Correct ticket={ticket} onDone={close} />}</Folded>}
              {adjust && ticket.unclaimed && <ReasonAction path={`laundry/tickets/${ticket.id}/give-up`} label={t('laundry.tickets.giveUp')} confirm={t('laundry.tickets.confirmGiveUp')} help={t('laundry.tickets.giveUpHelp')} />}
              {adjust && ticket.status === 'confirme' && <ReasonAction path={`laundry/tickets/${ticket.id}/cancel`} label={t('laundry.tickets.cancel')} confirm={t('laundry.tickets.confirmCancel')} help={t('laundry.tickets.cancelBilled')} />}
            </section>
          )}
        </>
      )}
    </LinenPage>
  )
}

/** Un geste rare, replié derrière son bouton. */
function Folded({ label, children }: { label: string; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false)
  if (!open) return <Button onClick={() => setOpen(true)}>{label}</Button>
  return <div className="w-full">{children(() => setOpen(false))}</div>
}

function Buttons({ label, pending, disabled, onCancel }: { label: string; pending: boolean; disabled?: boolean; onCancel?: () => void }) {
  const { t } = useTranslation()
  return <div className="flex flex-wrap gap-2"><Button type="submit" variant="primary" className="min-h-11" disabled={pending || disabled}>{label}</Button>{onCancel && <Button className="min-h-11" onClick={onCancel}>{t('common.back')}</Button>}</div>
}

function Facts({ ticket }: Props) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const by = (key: 'created' | 'confirmed' | 'ready' | 'handedOver' | 'cancelled' | 'givenUp', at: string | null, name: string | null) => at && t(`laundry.tickets.${key}`, { date: moment(at), name: name ?? '—' })
  const end = ticket.status === 'annule' ? 'cancelled' : ticket.status === 'non_reclame' ? 'givenUp' : 'handedOver'
  const steps = [by('created', ticket.created_at, ticket.created_by), by('confirmed', ticket.confirmed_at, ticket.confirmed_by), by('ready', ticket.ready_at, ticket.ready_by), by(end, ticket.closed_at, ticket.closed_by), ticket.handed_to && t('laundry.tickets.handedTo', { name: ticket.handed_to })].filter(Boolean)
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-center gap-2">{ticket.guest && <strong>{ticket.guest}</strong>} <TicketMarks row={ticket} /></p>
      <p>{[t('laundry.tickets.promisedFor', { date: moment(ticket.promised_at) }), ticket.departure && t('laundry.tickets.until', { date: showDates(ticket.departure) }), ticket.storage && t('laundry.tickets.storedAt', { place: ticket.storage })].filter(Boolean).join(' · ')}</p>
      {ticket.after_departure && isLive(ticket) && <p className="font-semibold text-amber-800">{t(ticket.late_accepted ? 'laundry.tickets.lateAccepted' : 'laundry.tickets.afterDeparture')}</p>}
      {ticket.leaving && <p>{[t(`laundry.tickets.leavings.${ticket.leaving}`), ticket.leaving_note].filter(Boolean).join(' : ')}</p>}
      {ticket.instructions && <p>{t('laundry.tickets.instructionsOf', { text: ticket.instructions })}</p>}
      {ticket.difference_answer && <p>{t('laundry.tickets.differenceOf', { count: ticket.announced ?? 0, answer: ticket.difference_answer })}</p>}
      {ticket.settlement && (
        <p>
          {t(`laundry.tickets.settled.${ticket.settlement}`)}
          {ticket.invoice && <> · {canHere('invoice.view') ? <Link className="underline" to={`/factures/${ticket.invoice_id}`}>{t('laundry.tickets.invoice', { number: ticket.invoice })}</Link> : t('laundry.tickets.invoice', { number: ticket.invoice })}</>}
          {ticket.due !== null && <> · {Number(ticket.due) > 0 ? t('laundry.tickets.due', { amount: amount(ticket.due, ticket.currency) }) : t('laundry.tickets.paid')}</>}
        </p>
      )}
      {ticket.reason && <p>{t('laundry.tickets.reasonOf', { reason: ticket.reason })}</p>}
      <ul className="text-sm text-neutral-600">{steps.map((s) => <li key={String(s)}>{s}</li>)}</ul>
    </div>
  )
}

function Lines({ lines, currency }: { lines: LaundryTicket['lines']; currency: string }) {
  const { t } = useTranslation()
  return (
    <ul className="divide-y">
      {lines.map((l) => (
        <li key={l.id} className="flex flex-wrap justify-between gap-x-4 py-2">
          <span><strong>{l.quantity} × {l.name}</strong>, {t(`laundry.tickets.services.${l.service}`)}<span className="block text-sm text-neutral-600">{[l.colour, l.brand, l.condition].filter(Boolean).join(' · ')}</span></span>
          <span className="tabular-nums">{amount(l.total, currency)}</span>
        </li>
      ))}
    </ul>
  )
}

function Content({ ticket }: Props) {
  const { t } = useTranslation()
  return (
    <section className="space-y-2">
      <CardTitle>{t('laundry.tickets.articles')}</CardTitle>
      <Lines lines={ticket.lines} currency={ticket.currency} />
      <p><strong>{t('laundry.tickets.totalOf', { count: ticket.pieces, total: amount(ticket.total, ticket.currency) })}</strong></p>
      {ticket.withdrawn.length > 0 && <details className="text-sm text-neutral-600"><summary>{t('laundry.tickets.withdrawn')}</summary><Lines lines={ticket.withdrawn} currency={ticket.currency} /></details>}
    </section>
  )
}

function Deposit({ ticket }: Props) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState({ settlement: ticket.stay_id ? 'chambre' : 'direct', answer: '', late: false })
  const different = ticket.announced !== null && ticket.announced !== ticket.pieces
  const confirm = useStep(ticket, 'confirm', () => ({ settlement: values.settlement, difference_answer: values.answer, late_accepted: values.late }))
  if (editing) return <TicketForm row={ticket} onDone={() => setEditing(false)} onCancel={() => setEditing(false)} />
  return (
    <>
      <Content ticket={ticket} />
      <form aria-label={t('laundry.tickets.confirm')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); confirm.mutate(undefined) }}>
        <CardTitle>{t('laundry.tickets.confirm')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('laundry.tickets.confirmHelp')}</p>
        {ticket.stay_id && (
          <div className="flex flex-wrap gap-4">
            {(['chambre', 'direct'] as const).map((s) => <label key={s} className="flex min-h-11 items-center gap-2"><input type="radio" name="settlement" checked={values.settlement === s} onChange={() => setValues({ ...values, settlement: s })} /> {t(`laundry.tickets.settlements.${s}`)}</label>)}
          </div>
        )}
        {different && <Field label={t('laundry.tickets.difference', { announced: ticket.announced, counted: ticket.pieces })} required maxLength={200} value={values.answer} onChange={(e) => setValues({ ...values, answer: e.target.value })} />}
        {ticket.after_departure && <label className="flex gap-2"><input type="checkbox" required checked={values.late} onChange={(e) => setValues({ ...values, late: e.target.checked })} /> {t('laundry.tickets.acceptLate')}</label>}
        <ErrorMessage error={confirm.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" className="min-h-11" disabled={confirm.isPending}>{t('laundry.tickets.confirmFor', { total: amount(ticket.total, ticket.currency) })}</Button>
          <Button className="min-h-11" onClick={() => setEditing(true)}>{t('laundry.edit')}</Button>
        </div>
      </form>
      <ReasonAction path={`laundry/tickets/${ticket.id}/cancel`} label={t('laundry.tickets.cancel')} confirm={t('laundry.tickets.confirmCancel')} />
    </>
  )
}

function Start({ ticket }: Props) {
  const { t } = useTranslation()
  const start = useStep(ticket, 'start', () => ({}))
  return (
    <div className="space-y-2">
      <p>{t('laundry.tickets.startHelp')}</p>
      <ErrorMessage error={start.error} />
      <Button variant="primary" className="min-h-11" disabled={start.isPending} onClick={() => start.mutate(undefined)}>{t('laundry.tickets.start')}</Button>
    </div>
  )
}

function Ready({ ticket }: Props) {
  const { t } = useTranslation()
  const [counted, setCounted] = useState('')
  const [storage, setStorage] = useState('')
  const ready = useStep(ticket, 'ready', () => ({ counted: pieces(counted), storage }))
  return (
    <form aria-label={t('laundry.tickets.check')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); ready.mutate(undefined) }}>
      <CardTitle>{t('laundry.tickets.check')}</CardTitle>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('laundry.tickets.counted')} required inputMode="numeric" pattern="[0-9]+" value={counted} onChange={(e) => setCounted(e.target.value)} />
        <Field label={t('laundry.tickets.storage')} maxLength={60} value={storage} onChange={(e) => setStorage(e.target.value)} />
      </div>
      <ErrorMessage error={ready.error} />
      <Buttons label={t('laundry.tickets.markReady')} pending={ready.isPending} />
    </form>
  )
}

function Bill({ ticket }: Props) {
  const { t } = useTranslation()
  const bill = useStep(ticket, 'bill', () => ({}))
  return (
    <div className="space-y-2">
      <p>{t('laundry.tickets.billHelp')}</p>
      <ErrorMessage error={bill.error} />
      <Button className="min-h-11" variant={ticket.status === 'pret' ? 'primary' : 'secondary'} disabled={bill.isPending} onClick={() => bill.mutate(undefined)}>{t('laundry.tickets.bill', { total: amount(ticket.total, ticket.currency) })}</Button>
    </div>
  )
}

function HandOver({ ticket, adjust }: Props & { adjust: boolean }) {
  const { t } = useTranslation()
  const [name, setName] = useState(ticket.guest ?? '')
  const [note, setNote] = useState('')
  const send = useStep(ticket, 'hand-over', () => ({ handed_to: name, note }))
  const unpaid = Number(ticket.due ?? 0) > 0
  return (
    <form aria-label={t('laundry.tickets.handOver')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <CardTitle>{t('laundry.tickets.handOver')}</CardTitle>
      <Field label={t('laundry.tickets.receiver')} required maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
      {unpaid && <p className="font-semibold text-amber-800">{t('laundry.tickets.payFirst', { amount: amount(ticket.due, ticket.currency) })}</p>}
      {unpaid && adjust && <Field label={t('laundry.tickets.unpaidReason')} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />}
      <ErrorMessage error={send.error} />
      <Buttons label={t('laundry.tickets.confirmHandOver')} pending={send.isPending} />
    </form>
  )
}

function Photos({ ticket, editable }: Props & { editable: boolean }) {
  const { t } = useTranslation()
  if (!editable && ticket.photos.length === 0) return null
  return (
    <section className="space-y-2">
      <CardTitle>{t('laundry.tickets.photos')}</CardTitle>
      <div className="flex flex-wrap gap-3">{ticket.photos.map((p) => <figure key={p.id} className="space-y-1"><Picture path={`laundry/tickets/photos/${p.id}`} alt={t(`laundry.tickets.moments.${p.moment}`)} /><figcaption className="text-sm">{t(`laundry.tickets.moments.${p.moment}`)}</figcaption></figure>)}</div>
      {editable && <FileButton path={`laundry/tickets/${ticket.id}/photos`} label={t('laundry.tickets.addPhoto')} />}
    </section>
  )
}

type Closable = Props & { onDone: () => void }

function PromiseForm({ ticket, onDone }: Closable) {
  const { t } = useTranslation()
  const [promised, setPromised] = useState(localTime(ticket.promised_at))
  const [late, setLate] = useState(false)
  const beyond = !!ticket.departure && promised.slice(0, 10) > ticket.departure
  const save = useStep(ticket, 'promise', () => ({ promised_at: new Date(promised).toISOString(), late_accepted: beyond && late }), onDone)
  return (
    <form className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <Field type="datetime-local" label={t('laundry.tickets.promised')} required value={promised} onChange={(e) => setPromised(e.target.value)} />
      {beyond && <label className="flex gap-2"><input type="checkbox" required checked={late} onChange={(e) => setLate(e.target.checked)} /> {t('laundry.tickets.acceptLate')}</label>}
      <ErrorMessage error={save.error} />
      <Buttons label={t('profile.save')} pending={save.isPending} onCancel={onDone} />
    </form>
  )
}

const LEAVINGS = ['attendre', 'expedier', 'garder'] as const

function Leaving({ ticket, onDone }: Closable) {
  const { t } = useTranslation()
  const [leaving, setLeaving] = useState<string>(ticket.leaving ?? 'attendre')
  const [note, setNote] = useState(ticket.leaving_note)
  const save = useStep(ticket, 'leaving', () => ({ leaving, note }), onDone)
  return (
    <form className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <Select label={t('laundry.tickets.leavingChoice')} value={leaving} onChange={(e) => setLeaving(e.target.value)}>{LEAVINGS.map((l) => <option key={l} value={l}>{t(`laundry.tickets.leavings.${l}`)}</option>)}</Select>
      <Field label={t('laundry.tickets.leavingNote')} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
      <ErrorMessage error={save.error} />
      <Buttons label={t('profile.save')} pending={save.isPending} onCancel={onDone} />
    </form>
  )
}

function Correct({ ticket, onDone }: Closable) {
  const { t } = useTranslation()
  const [lines, setLines] = useState<TicketLine[]>(linesOf(ticket, true))
  const [reason, setReason] = useState('')
  const save = useStep(ticket, 'correct', () => ({ lines: bodyOf(lines), reason }), onDone)
  return (
    <form aria-label={t('laundry.tickets.correct')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle>{t('laundry.tickets.correct')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('laundry.tickets.correctHelp')}</p>
      <LinesEditor lines={lines} currency={ticket.currency} onChange={setLines} />
      <Field label={t('laundry.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      <ErrorMessage error={save.error} />
      <Buttons label={t('laundry.tickets.saveCorrection')} pending={save.isPending} disabled={!totalOf(lines)} onCancel={onDone} />
    </form>
  )
}

const CLAIM_KINDS = ['perte', 'dommage'] as const

function Declare({ ticket, onDone }: Closable) {
  const { t } = useTranslation()
  const [values, setValues] = useState({ line_id: ticket.lines.length === 1 ? ticket.lines[0].id : '', kind: 'perte', quantity: '1', declaration: '' })
  const set = (part: Partial<typeof values>) => setValues({ ...values, ...part })
  const save = useStep(ticket, 'claim', () => ({ ...values, quantity: pieces(values.quantity) }), onDone)
  return (
    <form aria-label={t('laundry.tickets.claim')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle>{t('laundry.tickets.claim')}</CardTitle>
      <div className="grid gap-4 sm:grid-cols-3">
        <Select label={t('laundry.tickets.article')} required value={values.line_id} onChange={(e) => set({ line_id: e.target.value })}>
          <option value="">{t('laundry.choose')}</option>
          {ticket.lines.map((l) => <option key={l.id} value={l.id}>{l.name}, {t(`laundry.tickets.services.${l.service}`)}</option>)}
        </Select>
        <Select label={t('laundry.tickets.claimKind')} value={values.kind} onChange={(e) => set({ kind: e.target.value })}>{CLAIM_KINDS.map((k) => <option key={k} value={k}>{t(`laundry.tickets.claimKinds.${k}`)}</option>)}</Select>
        <Field label={t('laundry.quantity')} required inputMode="numeric" pattern="[1-9][0-9]*" value={values.quantity} onChange={(e) => set({ quantity: e.target.value })} />
      </div>
      <Field label={t('laundry.tickets.declaration')} required maxLength={300} value={values.declaration} onChange={(e) => set({ declaration: e.target.value })} />
      <ErrorMessage error={save.error} />
      <Buttons label={t('laundry.tickets.declare')} pending={save.isPending} onCancel={onDone} />
    </form>
  )
}

const OUTCOME_TONES = { resolu: 'good', reduction: 'warning', refuse: 'neutral' } as const

function Claims({ ticket, adjust }: Props & { adjust: boolean }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-2">
      <CardTitle>{t('laundry.tickets.claims')}</CardTitle>
      <ul className="divide-y">
        {ticket.claims.map((c) => (
          <li key={c.id} className="space-y-2 py-2">
            <p className="flex flex-wrap items-center gap-2"><strong>{c.quantity} × {c.article}, {t(`laundry.tickets.claimKinds.${c.kind}`)}</strong> <Badge tone={c.outcome ? OUTCOME_TONES[c.outcome] : 'critical'}>{t(c.outcome ? `laundry.tickets.outcomes.${c.outcome}` : 'laundry.tickets.toDecide')}</Badge>{c.amount && <span>{amount(c.amount, ticket.currency)}</span>}</p>
            <p>{c.declaration}</p>
            <p className="text-sm text-neutral-600">{t('laundry.tickets.declaredBy', { date: moment(c.created_at), name: c.created_by ?? '—' })}</p>
            {c.decided_at && <p className="text-sm text-neutral-600">{t('laundry.tickets.decidedBy', { date: moment(c.decided_at), name: c.decided_by ?? '—', decision: c.decision })}</p>}
            {!c.outcome && adjust && <Decide ticket={ticket} claim={c} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function Decide({ ticket, claim }: Props & { claim: Claim }) {
  const { t } = useTranslation()
  const [outcome, setOutcome] = useState<NonNullable<Claim['outcome']>>('resolu')
  const [money, setMoney] = useState('')
  const [decision, setDecision] = useState('')
  const less = outcome === 'reduction'
  const save = useOrgMutation(() => ({ path: `laundry/tickets/claims/${claim.id}/decide`, here: true, body: { outcome, decision, ...(less && { amount: decimal(money) }) } }))
  return (
    <form aria-label={t('laundry.tickets.decideOn', { name: claim.article })} className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Select label={t('laundry.tickets.outcome')} value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>
          {(['resolu', 'reduction', 'refuse'] as const).map((o) => <option key={o} value={o} disabled={o === 'reduction' && claim.own}>{t(`laundry.tickets.outcomes.${o}`)}</option>)}
        </Select>
        {less && <Field label={t('laundry.tickets.reduction', { limit: amount(claim.limit, ticket.currency) })} required inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" value={money} onChange={(e) => setMoney(e.target.value)} />}
      </div>
      {claim.own && <p className="text-sm text-neutral-600">{t('laundry.tickets.ownClaim')}</p>}
      <Field label={t('laundry.tickets.decision')} required maxLength={300} value={decision} onChange={(e) => setDecision(e.target.value)} />
      <ErrorMessage error={save.error} />
      <Buttons label={t('laundry.tickets.decide')} pending={save.isPending} />
    </form>
  )
}

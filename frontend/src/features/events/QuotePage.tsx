import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { shrink } from '@/features/maintenance/shrink'
import { Area } from '@/features/maintenance/shared'
import { amount, openPdf, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { shown } from './model'
import { OPEN } from './model'
import { CHANGE_TONES, CHANNELS, FAMILIES, QUOTE_TONES, type Channel, type Quote } from './quote'
import { QuoteEditor } from './QuoteEditor'
import { SignaturePad } from './SignaturePad'

type Act = { path?: string; method?: string; body?: Record<string, unknown> }
const useAct = <T = Quote,>(quote: Quote, onDone?: (data: T) => void) => useOrgMutation<T, Act>(({ path = '', method, body }) => ({ path: `events/quotes/${quote.id}${path}`, here: true, method, body }), onDone)

/** E203 : une version du devis, du brouillon à l'accord du client. */
export function QuotePage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Quote>(`events/quotes/${id}`)
  const [dirty, setDirty] = useState(false)
  const [round, setRound] = useState(0)
  if (!establishmentId) return <AdminPage title={t('banquets.quote.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const quote = found.data
  const open = quote !== undefined && OPEN.includes(quote.booking_status)
  const draft = quote?.status === 'brouillon'
  const editing = open && draft && canHere('event_quote.create')
  return (
    <AdminPage title={quote ? t('banquets.quote.named', { number: quote.number, title: quote.booking_title }) : t('banquets.quote.title')}
      back={quote ? `/banquets/dossiers/${quote.booking_id}` : '/banquets/dossiers'} loading={found.isPending} error={found.error}>
      {quote && (
        <>
          <Head quote={quote} />
          {editing ? <QuoteEditor key={`${quote.id}-${round}`} quote={quote} onDirty={setDirty} onReload={() => { setDirty(false); setRound(round + 1) }} /> : <Lines quote={quote} />}
          <Totals quote={quote} dirty={editing && dirty} />
          {quote.changes.length > 0 && <Changes quote={quote} />}
          {open && (draft || quote.status === 'en_accord') && canHere('event_quote.create') && <ApprovalCard quote={quote} dirty={dirty} />}
          {open && (draft || quote.status === 'envoye') && canHere('event_quote.send') && <SendCard quote={quote} dirty={dirty} />}
          {open && quote.status === 'envoye' && canHere('event_quote.send') && <AnswerCard quote={quote} />}
          {open && <NextCard quote={quote} />}
        </>
      )}
    </AdminPage>
  )
}

function Head({ quote }: { quote: Quote }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const [failure, setFailure] = useState<unknown>(null)
  const show = (name: string) => openPdf(`events/quotes/${quote.id}/${name}`, { organisationId, establishmentId }).then(() => setFailure(null), setFailure)
  const editable = quote.status === 'brouillon' || quote.status === 'en_accord'
  return (
    <section className="space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <span>{quote.booking_number}</span> <strong>{t('banquets.quote.version', { number: quote.number })}</strong>
        <Badge tone={QUOTE_TONES[quote.status]}>{t(`banquets.quote.statuses.${quote.status}`)}</Badge>
      </p>
      <p>{[quote.customer, t('banquets.people', { count: quote.guests }), quote.valid_until && t('banquets.quote.validShown', { date: showDates(quote.valid_until) }), quote.terms_name && t('banquets.quote.termsShown', { name: quote.terms_name })].filter(Boolean).join(' · ')}</p>
      {quote.accepted_at && quote.accepted_name && <p>{t(`banquets.quote.accepted.${quote.agreement_kind}`, { name: quote.accepted_name, date: shown(quote.accepted_at) })}</p>}
      {quote.document_sha256 && <p className="break-all text-xs text-neutral-600">{t('banquets.quote.fingerprint', { value: quote.document_sha256 })}</p>}
      {quote.closed_reason && <p>{t('banquets.quote.closedBecause', { reason: quote.closed_reason })}</p>}
      {quote.outdated && <p className="text-sm text-amber-800">{t('banquets.quote.outdated')}</p>}
      <div className="flex flex-wrap gap-2">
        {(editable || quote.has_document) && <Button onClick={() => show('document')}>{t(editable ? 'banquets.quote.preview' : 'banquets.quote.openPdf')}</Button>}
        {quote.has_contract && <Button variant="primary" onClick={() => show('contract')}>{t('banquets.quote.openContract')}</Button>}
        {quote.has_agreement && canHere('event_quote.send') && <Button onClick={() => show('agreement')}>{t('banquets.quote.openAgreement')}</Button>}
      </div>
      <ErrorMessage error={failure} />
    </section>
  )
}

function Lines({ quote }: { quote: Quote }) {
  const { t } = useTranslation()
  const costs = quote.margin !== null
  return (
    <section className="space-y-4">
      <CardTitle>{t('banquets.quote.lines')}</CardTitle>
      {quote.lines.length === 0 && <p>{t('banquets.quote.noLine')}</p>}
      {quote.note && <p className="whitespace-pre-line">{quote.note}</p>}
      {FAMILIES.map((family) => {
        const lines = quote.lines.filter((l) => l.family === family)
        return lines.length > 0 && (
          <div key={family} className="space-y-1">
            <h3 className="font-semibold">{t(`banquets.quote.families.${family}`)}</h3>
            {family === 'hebergement' && <p className="text-sm text-neutral-600">{t('banquets.quote.lodgingHelp')}</p>}
            <ul className="divide-y">
              {lines.map((l) => (
                <li key={l.id} className="flex flex-wrap items-baseline justify-between gap-x-4 py-2">
                  <span>{l.label}
                    <span className="block text-sm text-neutral-600">
                      {[`${Number(l.count).toLocaleString('fr-FR')} × ${amount(l.unit_price, quote.currency)}`, l.per_person && t('banquets.quote.eachShown'), Number(l.discount_percent) > 0 && t('banquets.quote.discountShown', { value: Number(l.discount_percent).toLocaleString('fr-FR') }), l.on_date && showDates(l.on_date), l.package,
                        l.cost !== null && (costs || family === 'prestataire') && t('banquets.quote.costShown', { amount: amount(l.cost, quote.currency) })].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                  <span>{amount(family === 'hebergement' ? l.total : l.total_ht, quote.currency)}</span>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </section>
  )
}

function Totals({ quote, dirty }: { quote: Quote; dirty: boolean }) {
  const { t } = useTranslation()
  const money = (value: string) => amount(value, quote.currency)
  const rows: [string, string][] = [
    ...(Number(quote.total_discount) > 0 ? [[t('banquets.quote.totalDiscount'), money(quote.total_discount)] as [string, string]] : []),
    [t('banquets.quote.totalHt'), money(quote.total_ht)],
    ...quote.taxes.map((x): [string, string] => [x.name, money(x.amount)]),
  ]
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.quote.totals')}</CardTitle>
      {dirty && <p className="text-sm text-amber-800">{t('banquets.quote.dirty')}</p>}
      <dl className="max-w-md space-y-1">
        {rows.map(([name, value]) => <div key={name} className="flex justify-between gap-4"><dt>{name}</dt><dd>{value}</dd></div>)}
        <div className="flex justify-between gap-4 border-t border-neutral-300 pt-1 text-lg font-semibold"><dt>{t('banquets.quote.total')}</dt><dd>{money(quote.total)}</dd></div>
      </dl>
      {Number(quote.total_lodging) > 0 && <p className="text-sm text-neutral-600">{t('banquets.quote.lodgingTotal', { amount: money(quote.total_lodging) })}</p>}
      {quote.margin && (
        <p>{t('banquets.quote.margin', { amount: money(quote.margin.margin) })}{quote.margin.percent !== null && ` (${Number(quote.margin.percent).toLocaleString('fr-FR')} %)`}
          <span className="block text-sm text-neutral-600">{t('banquets.quote.marginHelp', { cost: money(quote.margin.cost) })}{quote.margin.unknown > 0 && ` ${t('banquets.quote.marginUnknown', { count: quote.margin.unknown })}`}</span></p>
      )}
    </section>
  )
}

function Changes({ quote }: { quote: Quote }) {
  const { t } = useTranslation()
  type Side = NonNullable<Quote['changes'][number]['after']>
  const side = (s: Side) => [`${Number(s.count).toLocaleString('fr-FR')} × ${amount(s.unit_price, quote.currency)}`, Number(s.discount_percent) > 0 && t('banquets.quote.discountShown', { value: Number(s.discount_percent).toLocaleString('fr-FR') }), s.on_date && showDates(s.on_date), amount(s.total_ht, quote.currency)].filter(Boolean).join(' · ')
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.quote.changes', { number: quote.number - 1 })}</CardTitle>
      <ul className="divide-y">
        {quote.changes.map((c, i) => (
          <li key={i} className="space-y-1 py-2">
            <p className="flex flex-wrap items-center gap-2"><Badge tone={CHANGE_TONES[c.change]}>{t(`banquets.quote.change.${c.change}`)}</Badge> <strong>{(c.after ?? c.before)!.label}</strong></p>
            {c.before && <p className="text-sm text-neutral-600">{t('banquets.quote.was', { value: side(c.before) })}{c.after && c.after.label !== c.before.label && ` (${c.before.label})`}</p>}
            {c.after && <p className="text-sm">{t('banquets.quote.now', { value: side(c.after) })}</p>}
          </li>
        ))}
      </ul>
    </section>
  )
}

function ApprovalCard({ quote, dirty }: { quote: Quote; dirty: boolean }) {
  const { t } = useTranslation()
  const act = useAct(quote)
  const waiting = quote.status === 'en_accord'
  if (!waiting && !quote.needs_approval && !quote.discount_approved && !quote.approval_note) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.quote.approval')}</CardTitle>
      <p>{t(waiting ? 'banquets.quote.approvalWaiting' : quote.discount_approved ? 'banquets.quote.approvalGiven' : quote.needs_approval ? 'banquets.quote.approvalNeeded' : 'banquets.quote.approvalNone')}</p>
      {quote.decrease && <p>{t('banquets.quote.decrease', { value: amount(quote.decrease, quote.currency) })}</p>}
      {quote.approval_note && <p>{t('banquets.quote.approvalNote', { note: quote.approval_note })}</p>}
      <ErrorMessage error={act.error} />
      {waiting
        ? <Button disabled={act.isPending} onClick={() => act.mutate({ path: `/approval?version=${quote.version}`, method: 'DELETE' })}>{t('banquets.quote.withdraw')}</Button>
        : quote.needs_approval && <Button variant="primary" disabled={act.isPending || dirty} onClick={() => act.mutate({ path: '/approval', body: { version: quote.version } })}>{t('banquets.quote.askApproval')}</Button>}
    </section>
  )
}

function SendCard({ quote, dirty }: { quote: Quote; dirty: boolean }) {
  const { t } = useTranslation()
  const [channel, setChannel] = useState<Channel>(quote.customer_email ? 'email' : 'main_propre')
  const send = useAct(quote)
  const again = quote.status === 'envoye'
  return (
    <section className="space-y-4">
      <CardTitle>{t(again ? 'banquets.quote.sendings' : 'banquets.quote.send')}</CardTitle>
      {again ? (
        <ul className="divide-y">
          {quote.sendings.map((s) => (
            <li key={s.id} className="py-2">
              {t(`banquets.quote.channels.${s.channel}`)} {s.email} · {shown(s.sent_at ?? s.created_at)} · {s.sent_by}{' '}
              {s.channel === 'email' && <Badge tone={s.status === 'envoye' ? 'good' : s.status === 'echec' ? 'critical' : 'warning'}>{t(`banquets.quote.sendingStatuses.${s.status}`)}</Badge>}
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-neutral-600">{t('banquets.quote.sendHelp')}</p>}
      {dirty && <p className="text-sm text-amber-800">{t('banquets.quote.saveFirst')}</p>}
      <form className="form-grid" onSubmit={(e) => {
        e.preventDefault()
        send.mutate({ path: '/send', body: { version: quote.version, ...Object.fromEntries(new FormData(e.currentTarget)) } })
      }}>
        <Select name="channel" label={t('banquets.quote.channel')} value={channel} onChange={(e) => setChannel(e.target.value as Channel)}>
          {CHANNELS.map((c) => <option key={c} value={c}>{t(`banquets.quote.channels.${c}`)}</option>)}
        </Select>
        {channel === 'email' && <Field name="email" type="email" label={t('banquets.quote.email')} defaultValue={quote.customer_email} required />}
        {channel === 'email' && <Area name="message" label={t('banquets.quote.message')} maxLength={2000} />}
        <ErrorMessage error={send.error} />
        <Button type="submit" variant={again ? 'secondary' : 'primary'} disabled={send.isPending || dirty}>{t(again ? 'banquets.quote.sendAgain' : 'banquets.quote.sendNow')}</Button>
      </form>
    </section>
  )
}

/** Accord signé à l'écran ou joint, ou refus. */
function AnswerCard({ quote }: { quote: Quote }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [kind, setKind] = useState<'signature' | 'accord_joint'>('signature')
  const [name, setName] = useState('')
  const [proof, setProof] = useState<Blob | null>(null)
  const refuse = useAct(quote)
  const accept = useMutation({
    mutationFn: async () => {
      const form = new FormData()
      form.append('version', String(quote.version))
      form.append('kind', kind)
      form.append('name', name)
      form.append('file', proof instanceof File ? await shrink(proof) : new File([proof!], 'signature.png', { type: 'image/png' }))
      return upload<Quote>(`events/quotes/${quote.id}/accept`, { organisationId, establishmentId }, form)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  return (
    <section className="space-y-4">
      <CardTitle>{t('banquets.quote.answer')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.quote.answerHelp')}</p>
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); accept.mutate() }}>
        <Select label={t('banquets.quote.agreement')} value={kind} onChange={(e) => { setKind(e.target.value as typeof kind); setProof(null) }}>
          {(['signature', 'accord_joint'] as const).map((k) => <option key={k} value={k}>{t(`banquets.quote.agreements.${k}`)}</option>)}
        </Select>
        <Field label={t('banquets.quote.signer')} required maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
        {kind === 'signature'
          ? <SignaturePad onChange={setProof} />
          : <Field type="file" accept="application/pdf,image/jpeg,image/png" label={t('banquets.quote.agreementFile')} onChange={(e) => setProof(e.target.files?.[0] ?? null)} />}
        <ErrorMessage error={accept.error} />
        <Button type="submit" variant="primary" disabled={accept.isPending || !proof || !name.trim()}>{t('banquets.quote.accept')}</Button>
      </form>
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); refuse.mutate({ path: '/refuse', body: { version: quote.version, reason: new FormData(e.currentTarget).get('reason') } }) }}>
        <Field name="reason" label={t('banquets.quote.refuseReason')} maxLength={300} required />
        <ErrorMessage error={refuse.error} />
        <Button type="submit" disabled={refuse.isPending}>{t('banquets.quote.refuse')}</Button>
      </form>
    </section>
  )
}

function NextCard({ quote }: { quote: Quote }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const revise = useAct(quote, (made) => navigate(`/banquets/devis/${made.id}`))
  const remove = useAct<void>(quote, () => navigate(`/banquets/dossiers/${quote.booking_id}`, { replace: true }))
  if (!canHere('event_quote.create') || quote.status === 'en_accord') return null
  const draft = quote.status === 'brouillon'
  return (
    <section className="space-y-3">
      <CardTitle>{t(draft ? 'banquets.quote.discard' : 'banquets.quote.nextVersion')}</CardTitle>
      <p className="text-sm text-neutral-600">{t(draft ? 'banquets.quote.discardHelp' : quote.has_open_version ? 'banquets.quote.alreadyOpen' : 'banquets.quote.nextHelp')}</p>
      <ErrorMessage error={revise.error ?? remove.error} />
      {draft
        ? <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate({ path: `?version=${quote.version}`, method: 'DELETE' })}>{t('banquets.quote.discard')}</Button>
        : quote.has_open_version
          ? <LinkButton to={`/banquets/dossiers/${quote.booking_id}`}>{t('banquets.open')}</LinkButton>
          : <Button disabled={revise.isPending} onClick={() => revise.mutate({ path: '/revise' })}>{t('banquets.quote.prepareNext')}</Button>}
    </section>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { LanguageSelect } from '@/features/admin/shared'

type Schemas = components['schemas']
type Reservation = Schemas['Reservation']
type WatchEntry = Schemas['WatchEntry']
type Review = Schemas['Review']
type LostItem = Schemas['LostItem']

/**
 * Vigilance (6.9) : la réception sait qu'une décision est attendue, sans le motif ; un
 * responsable lit le motif (lecture journalisée) et décide.
 */
export function WatchPanel({ reservation: r }: { reservation: Reservation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [shown, setShown] = useState(false)
  const entries = useHereQuery<WatchEntry[]>(`pms/reservations/${r.id}/watchlist`, shown)
  const decide = useOrgMutation<null, { accepted: boolean; comment: string }>((body) => ({
    path: `pms/reservations/${r.id}/watchlist`, here: true, body,
  }))
  if (r.watchlist === 'aucune') return null
  const ask = (accepted: boolean) => {
    const comment = window.prompt(t('watchlist.comment'))
    if (comment?.trim()) decide.mutate({ accepted, comment })
  }
  const waiting = r.status === 'option' || r.status === 'confirmee'
  return (
    <section className="space-y-2 rounded border border-amber-500 bg-amber-50 p-3">
      <p className="font-medium">{t(`watchlist.states.${r.watchlist}`)}</p>
      <div className="flex flex-wrap gap-2">
        {canHere('watchlist.view') && !shown && <Button onClick={() => setShown(true)}>{t('watchlist.showReason')}</Button>}
        {waiting && canHere('watchlist.manage') && (
          <>
            <Button variant="primary" disabled={decide.isPending} onClick={() => ask(true)}>{t('watchlist.accept')}</Button>
            <Button disabled={decide.isPending} onClick={() => ask(false)}>{t('watchlist.refuse')}</Button>
          </>
        )}
      </div>
      {entries.data?.map((e) => <p key={e.id}>{e.customer_name} · {t(`watchlist.kinds.${e.kind}`)} : {e.reason}</p>)}
      <ErrorMessage error={entries.error ?? decide.error} />
    </section>
  )
}

/** Pré-enregistrement (6.10) : envoi du lien, puis vérification de la saisie du client. */
export function PreRegistrationPanel({ reservation: r }: { reservation: Reservation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [opened, setOpened] = useState(false)
  const current = r.pre_registration
  const received = current?.status === 'recu'
  const send = useOrgMutation<Schemas['SentLink'], Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}/pre-registration`, here: true, body: { email: v.email ?? '', language: v.language ?? '' },
  }))
  if (r.status !== 'option' && r.status !== 'confirmee') return null
  return (
    <section className="space-y-2">
      <h2 className="font-medium">{t('preRegistration.panel')}</h2>
      {current && (
        <p className="text-sm">
          {t(`preRegistration.statuses.${current.status}`)}{current.email && ` · ${current.email}`}
          {current.automatic && ` · ${t('preRegistration.automatic')}`}
          {current.sent_at && ` · ${new Date(current.sent_at).toLocaleString()}`}
          {current.status === 'en_attente' && !!current.attempts && ` · ${t('confirmation.attempts', { count: current.attempts })}`}
        </p>
      )}
      {received && canHere('stay.check_in') && canHere('customer.sensitive') && (
        opened ? <ReviewCard id={current.id} onDone={() => setOpened(false)} /> : <Button onClick={() => setOpened(true)}>{t('preRegistration.check')}</Button>
      )}
      {!received && canHere('reservation.edit') && (
        <Form onSubmit={send.mutate} pending={send.isPending} error={send.error} submit={t(current ? 'preRegistration.resend' : 'preRegistration.send')}>
          <Field name="email" type="email" label={t('preRegistration.email')} placeholder={t('preRegistration.emailHint')} />
          <LanguageSelect name="language" label={t('preRegistration.language')} inherit={t('preRegistration.customerLanguage')} />
        </Form>
      )}
      {send.data && (
        <div role="status" className="space-y-1 rounded border border-emerald-600 bg-emerald-50 p-3 text-sm">
          <p>{send.data.email ? t('preRegistration.sentTo', { email: send.data.email }) : t('preRegistration.noEmail')}</p>
          <p className="break-all font-mono">{send.data.url}</p>
          <button type="button" className="underline" onClick={() => void navigator.clipboard.writeText(send.data!.url)}>{t('preRegistration.copy')}</button>
        </div>
      )}
    </section>
  )
}

function ReviewCard({ id, onDone }: { id: string; onDone: () => void }) {
  const { t } = useTranslation()
  const review = useHereQuery<Review>(`pms/pre-registrations/${id}`)
  const approve = useOrgMutation<null, boolean>((force) => ({ path: `pms/pre-registrations/${id}/approve`, here: true, body: { force } }), onDone)
  const reject = useOrgMutation<null, string>((note) => ({ path: `pms/pre-registrations/${id}/reject`, here: true, body: { note } }), onDone)
  const d = review.data
  const typed = d ? `${d.first_name} ${d.last_name}` : ''
  const twin = approve.error instanceof ApiError && approve.error.code === 'DOUBLON_PROBABLE'
  return (
    <div className="space-y-2 rounded border border-neutral-300 p-3">
      <ErrorMessage error={review.error} />
      {d && (
        <>
          <dl className="grid grid-cols-2 gap-x-3 text-sm">
            <dt>{t('preRegistration.typedName')}</dt><dd>{typed}</dd>
            <dt>{t('preRegistration.birthDate')}</dt><dd>{d.birth_date ?? '—'}</dd>
            <dt>{t('preRegistration.nationality')}</dt><dd>{d.nationality || '—'}</dd>
            <dt>{t(`preRegistration.documents.${d.document_type}`)}</dt>
            <dd className="font-mono">{d.document_number} {d.document_country}</dd>
            <dt>{t('preRegistration.validUntil')}</dt><dd>{d.document_valid_until ?? '—'}</dd>
            <dt>{t('booking.expectedArrival')}</dt><dd>{d.arrival_time?.slice(0, 5) ?? '—'}</dd>
            <dt>{t('booking.requests')}</dt><dd>{d.preferences || '—'}</dd>
          </dl>
          {typed.toLowerCase() !== d.current_name.toLowerCase() && (
            <p className="text-sm text-amber-700">{t('preRegistration.nameDiffers', { name: d.current_name })}</p>
          )}
          <p className="text-sm">{t('preRegistration.approveHelp')}</p>
          <ErrorMessage error={approve.error ?? reject.error} />
          <div className="flex flex-wrap gap-2">
            <Button disabled={approve.isPending} onClick={() => approve.mutate(twin)}>{t(twin ? 'preRegistration.approveAnyway' : 'preRegistration.approve')}</Button>
            <Button disabled={reject.isPending} onClick={() => {
              const note = window.prompt(t('preRegistration.rejectReason'))
              if (note?.trim()) reject.mutate(note)
            }}>{t('preRegistration.reject')}</Button>
          </div>
        </>
      )}
    </div>
  )
}

/** Objets oubliés rappelés sur la fiche, au départ notamment (7.5). */
export function LostItemsReminder({ reservation: r }: { reservation: Reservation }) {
  const { t } = useTranslation()
  const items = useHereQuery<LostItem[]>(`pms/lost-items?status=garde&reservation=${r.id}`)
  if (!items.data?.length) return null
  return (
    <section className="rounded border border-amber-500 bg-amber-50 p-3 text-sm">
      <p className="font-medium">{t('lostItems.reminder')}</p>
      <ul>{items.data.map((i) => <li key={i.id}>{i.description} · {i.place}{i.storage && ` · ${i.storage}`}</li>)}</ul>
    </section>
  )
}

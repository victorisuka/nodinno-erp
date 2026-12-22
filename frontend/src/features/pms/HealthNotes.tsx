import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'

type Note = components['schemas']['HealthNote']

/** Consignes de santé (7.7) : le détail se demande note par note, et sa lecture est journalisée. */
export function HealthNotes({ customerId, reservationId }: { customerId?: string; reservationId?: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const path = customerId ? `pms/customers/${customerId}/health-notes` : `pms/reservations/${reservationId}/health-notes`
  const allowed = canHere('health_note.view')
  const manages = !!customerId && canHere('health_note.manage')
  const [adding, setAdding] = useState(false)
  const notes = useHereQuery<Note[]>(path, allowed)
  const add = useOrgMutation<Note, Record<string, string>>((v) => ({
    path, here: true, body: { detail: v.detail, instruction: v.instruction, consent: v.consent === 'on' },
  }), () => setAdding(false))
  if (!allowed || !notes.data || (notes.data.length === 0 && !manages)) return null
  return (
    <section className="space-y-2">
      <h2 className="font-medium">{t('health.title')}</h2>
      {notes.data.length === 0 && <p className="text-sm">{t('health.none')}</p>}
      <ul className="space-y-2 text-sm">
        {notes.data.map((note) => <NoteLine key={note.id} note={note} named={!customerId} manages={manages} />)}
      </ul>
      {manages && !adding && <Button onClick={() => setAdding(true)}>{t('health.add')}</Button>}
      {adding && (
        <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('health.save')}>
          <Field name="detail" label={t('health.detail')} required maxLength={500} autoComplete="off" />
          <Field name="instruction" label={t('health.instruction')} maxLength={200} autoComplete="off" />
          <p className="text-sm text-neutral-600">{t('health.instructionHelp')}</p>
          <label className="flex gap-2 text-sm"><input type="checkbox" name="consent" required /> {t('health.consent')}</label>
        </Form>
      )}
    </section>
  )
}

function NoteLine({ note, named, manages }: { note: Note; named: boolean; manages: boolean }) {
  const { t } = useTranslation()
  const [detail, setDetail] = useState('')
  const reveal = useOrgMutation<{ detail: string }>(
    () => ({ path: `pms/health-notes/${note.id}/reveal`, here: true }),
    (data) => setDetail(data.detail),
  )
  const remove = useOrgMutation(() => ({ path: `pms/health-notes/${note.id}`, method: 'DELETE', body: undefined, here: true }))
  return (
    <li className="space-y-1">
      <p>
        {named && `${note.customer_name} · `}{note.instruction || t('health.noInstruction')}
        <span className="text-neutral-600"> · {t('health.addedBy', { name: note.added_by, date: new Date(note.created_at).toLocaleDateString('fr-FR') })}</span>
      </p>
      {detail && <p className="font-medium">{detail}</p>}
      <div className="flex gap-3">
        {detail
          ? <button type="button" className="underline" onClick={() => setDetail('')}>{t('health.hide')}</button>
          : <button type="button" className="underline" disabled={reveal.isPending} onClick={() => reveal.mutate(undefined)}>{t('health.reveal')}</button>}
        {manages && (
          <button type="button" className="underline" disabled={remove.isPending}
            onClick={() => { if (window.confirm(t('health.removeConfirm'))) remove.mutate(undefined) }}>{t('health.remove')}</button>
        )}
      </div>
      <ErrorMessage error={reveal.error ?? remove.error} />
    </li>
  )
}

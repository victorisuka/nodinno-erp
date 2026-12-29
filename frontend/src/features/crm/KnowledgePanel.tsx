import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { BirthdayFields } from './BirthdayFields'
import { FAMILIES, complete, dayOf, monthName, type Birthday } from './model'

type Schemas = components['schemas']
type Tastes = Schemas['CustomerTastes']
type Preference = Schemas['CustomerPreference']
type Note = Schemas['CustomerNote']
type Visibility = Schemas['NoteVisibilityEnum']

const TONES: Record<Preference['state'], Tone> = { durable: 'good', a_verifier: 'warning', a_confirmer: 'info', observee: 'neutral' }
const MAX = 280

/** À savoir sur un client : ses goûts, son anniversaire et les remarques de l'équipe (section 4). */
export function KnowledgePanel({ customerId, person }: { customerId: string; person: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const allowed = canHere('customer_profile.view_summary')
  const base = `crm/profiles/${customerId}`
  const tastes = useHereQuery<Tastes>(`${base}/preferences`, allowed)
  const notes = useHereQuery<Note[]>(`${base}/notes`, allowed)
  if (!allowed || !tastes.data || !notes.data) return null
  return (
    <section className="space-y-5">
      <Preferences base={base} rows={tastes.data.preferences} />
      {person && <BirthdayPart base={base} data={tastes.data} />}
      <Notes base={base} rows={notes.data} />
      <p className="text-sm text-neutral-600">{t('knowledge.health')}</p>
    </section>
  )
}

function Preferences({ base, rows }: { base: string; rows: Preference[] }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const edits = canHere('customer_preference.edit')
  const [adding, setAdding] = useState(false)
  const confirm = useOrgMutation<unknown, string>((id) => ({ path: `crm/preferences/${id}/confirm`, here: true }))
  const remove = useOrgMutation<unknown, string>((id) => ({ path: `crm/preferences/${id}`, method: 'DELETE', body: undefined, here: true }))
  const busy = confirm.isPending || remove.isPending
  return (
    <div className="space-y-3">
      <CardTitle action={edits && <Button onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'knowledge.add')}</Button>}>{t('knowledge.preferences')}</CardTitle>
      {adding && <AddPreference base={base} known={rows} onDone={() => setAdding(false)} />}
      {rows.length === 0 && !adding && <p className="text-sm">{t('knowledge.noPreference')}</p>}
      <ul className="divide-y">
        {rows.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
            <span className="min-w-40 flex-1">
              <strong>{row.label}</strong>
              <span className="block text-sm text-neutral-600">{t(`knowledge.sources.${row.source}`)}{row.confirmed_at && ` · ${dayOf(row.confirmed_at)}`}</span>
            </span>
            {row.state !== 'durable' && <Badge tone={TONES[row.state]}>{t(`knowledge.states.${row.state}`)}</Badge>}
            {edits && ['a_verifier', 'a_confirmer'].includes(row.state) && <Button disabled={busy} aria-label={t('knowledge.confirmOf', { label: row.label })} onClick={() => confirm.mutate(row.id)}>{t('knowledge.confirm')}</Button>}
            {edits && <button type="button" className="text-sm underline" disabled={busy} aria-label={t('knowledge.removeOf', { label: row.label })} onClick={() => remove.mutate(row.id)}>{t('knowledge.remove')}</button>}
          </li>
        ))}
      </ul>
      <ErrorMessage error={confirm.error ?? remove.error} />
    </div>
  )
}

function AddPreference({ base, known, onDone }: { base: string; known: Preference[]; onDone: () => void }) {
  const { t } = useTranslation()
  const types = useHereQuery<Schemas['PreferenceType'][]>('crm/preference-types')
  const [code, setCode] = useState('')
  const [source, setSource] = useState<'client' | 'equipe'>('client')
  const add = useOrgMutation(() => ({ path: `${base}/preferences`, here: true, body: { code, source } }), onDone)
  // Déjà dite par le client : la redire ne changerait que sa date.
  const settled = new Set(known.filter((k) => k.state === 'durable').map((k) => k.code))
  const open = (types.data ?? []).filter((row) => row.status === 'active' && !settled.has(row.code))
  const clientOnly = open.find((row) => row.code === code)?.client_only
  return (
    <form className="form-grid" onSubmit={(e) => { e.preventDefault(); add.mutate(undefined) }}>
      <Select label={t('knowledge.preference')} required value={code} onChange={(e) => setCode(e.target.value)}>
        <option value="">{t('knowledge.choose')}</option>
        {FAMILIES.filter((family) => open.some((row) => row.family === family)).map((family) => (
          <optgroup key={family} label={t(`preferences.families.${family}`)}>
            {open.filter((row) => row.family === family).map((row) => <option key={row.code} value={row.code}>{row.label}</option>)}
          </optgroup>
        ))}
      </Select>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium text-neutral-700">{t('knowledge.source')}</legend>
        {(['client', 'equipe'] as const).map((value) => (
          <label key={value} className="flex gap-2">
            <input type="radio" name="source" checked={source === value} onChange={() => setSource(value)} /> {t(`knowledge.sources.${value}`)}
          </label>
        ))}
        <p className="text-sm text-neutral-600">{t(clientOnly ? 'knowledge.clientOnly' : 'knowledge.sourceHelp')}</p>
      </fieldset>
      <ErrorMessage error={types.error ?? add.error} />
      <Button type="submit" variant="primary" disabled={!code || add.isPending}>{t('knowledge.savePreference')}</Button>
    </form>
  )
}

function BirthdayPart({ base, data }: { base: string; data: Tastes }) {
  const { t, i18n } = useTranslation()
  const { canHere } = useOrganisation()
  const [value, setValue] = useState<Partial<Birthday> | null>(null)
  const save = useOrgMutation<unknown, Birthday | null>((body) => ({ path: `${base}/birthday`, method: body ? 'PUT' : 'DELETE', body: body ?? undefined, here: true }), () => setValue(null))
  const edits = canHere('customer_preference.edit')
  const { birthday, birthday_known: known } = data
  const ready = value && complete(value)
  return (
    <div className="space-y-3">
      <h3 className="font-semibold">{t('knowledge.birthday')}</h3>
      <p className="flex flex-wrap items-center gap-3">
        <span>{birthday ? `${birthday.day} ${monthName(birthday.month, i18n.language)}` : t(known ? 'knowledge.birthdayKnown' : 'knowledge.birthdayUnknown')}</span>
        {edits && <Button onClick={() => setValue(value ? null : birthday ?? {})}>{t(value ? 'common.cancel' : known ? 'knowledge.change' : 'knowledge.fill')}</Button>}
        {edits && known && !value && <button type="button" className="text-sm underline" disabled={save.isPending} onClick={() => save.mutate(null)}>{t('knowledge.forgetBirthday')}</button>}
      </p>
      {value && (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (ready) save.mutate(ready) }}>
          <BirthdayFields value={value} onChange={setValue} required />
          <p className="text-sm text-neutral-600">{t('knowledge.birthdayHelp')}</p>
          <Button type="submit" variant="primary" disabled={!ready || save.isPending}>{t('knowledge.saveBirthday')}</Button>
        </form>
      )}
      <ErrorMessage error={save.error} />
    </div>
  )
}

function Notes({ base, rows }: { base: string; rows: Note[] }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [writing, setWriting] = useState(false)
  const live = rows.filter((row) => !row.replaced && !row.hidden_at)
  const past = rows.filter((row) => row.replaced || row.hidden_at)
  const writes = canHere('customer_note.create')
  return (
    <div className="space-y-3">
      <CardTitle action={writes && <Button onClick={() => setWriting(!writing)}>{t(writing ? 'common.cancel' : 'knowledge.write')}</Button>}>{t('knowledge.notes')}</CardTitle>
      {writing && <NoteForm path={`${base}/notes`} onDone={() => setWriting(false)} />}
      {live.length === 0 && !writing && <p className="text-sm">{t('knowledge.noNote')}</p>}
      <ul className="divide-y">{live.map((row) => <NoteLine key={row.id} row={row} />)}</ul>
      {past.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm underline">{t('knowledge.traced', { count: past.length })}</summary>
          <ul className="divide-y">{past.map((row) => <NoteLine key={row.id} row={row} />)}</ul>
        </details>
      )}
    </div>
  )
}

function NoteLine({ row }: { row: Note }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [doing, setDoing] = useState<'' | 'edit' | 'hide'>('')
  const [reason, setReason] = useState('')
  const hide = useOrgMutation(() => ({ path: `crm/notes/${row.id}/hide`, here: true, body: { reason } }), () => setDoing(''))
  const live = !row.replaced && !row.hidden_at
  const edits = live && row.here && canHere('customer_note.create')
  return (
    <li className="space-y-1 py-2">
      <p className="whitespace-pre-line">{row.body}</p>
      <p className="flex flex-wrap items-center gap-2 text-sm text-neutral-600">
        <span>{[row.author, dayOf(row.created_at), row.establishment].filter(Boolean).join(' · ')}</span>
        {row.visibility === 'relation' && <Badge>{t('knowledge.visibilities.relation')}</Badge>}
        {row.replaced && <Badge>{t('knowledge.replaced')}</Badge>}
        {row.hidden_at && <Badge tone="warning">{t('knowledge.hidden')}</Badge>}
        {edits && <button type="button" className="underline" onClick={() => setDoing(doing === 'edit' ? '' : 'edit')}>{t(row.correctable ? 'knowledge.correct' : 'knowledge.replace')}</button>}
        {live && row.here && canHere('customer_note.hide') && <button type="button" className="underline" onClick={() => setDoing(doing === 'hide' ? '' : 'hide')}>{t('knowledge.hide')}</button>}
      </p>
      {row.hidden_at && <p className="text-sm">{t('knowledge.hiddenBy', { name: row.hidden_by, date: dayOf(row.hidden_at), reason: row.hidden_reason })}</p>}
      {doing === 'edit' && <NoteForm row={row} path={row.correctable ? `crm/notes/${row.id}` : `crm/notes/${row.id}/replace`} method={row.correctable ? 'PUT' : 'POST'} onDone={() => setDoing('')} />}
      {doing === 'hide' && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); hide.mutate(undefined) }}>
          <label className="min-w-60 flex-1 space-y-1.5">
            <span className="block text-sm font-medium">{t('knowledge.hideReason')}</span>
            <input className="control" required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <Button type="submit" variant="danger" disabled={!reason.trim() || hide.isPending}>{t('knowledge.hideConfirm')}</Button>
          <ErrorMessage error={hide.error} />
        </form>
      )}
    </li>
  )
}

function NoteForm({ row, path, method = 'POST', onDone }: { row?: Note; path: string; method?: string; onDone: () => void }) {
  const { t } = useTranslation()
  const [body, setBody] = useState(row?.body ?? '')
  const [visibility, setVisibility] = useState<Visibility>(row?.visibility ?? 'etablissement')
  const save = useOrgMutation(() => ({ path, method, here: true, body: { body, visibility } }), onDone)
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium text-neutral-700">{t('knowledge.note')}</span>
        <textarea className="control min-h-20" required maxLength={MAX} value={body} onChange={(e) => setBody(e.target.value)} />
        <span className="block text-sm text-neutral-600">{t('knowledge.noteRule')} {t('knowledge.left', { count: MAX - body.length })}</span>
      </label>
      <Select label={t('knowledge.visibility')} value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)}>
        {(['etablissement', 'relation'] as const).map((v) => <option key={v} value={v}>{t(`knowledge.visibilities.${v}`)}</option>)}
      </Select>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={!body.trim() || save.isPending}>{t('knowledge.saveNote')}</Button>
    </form>
  )
}

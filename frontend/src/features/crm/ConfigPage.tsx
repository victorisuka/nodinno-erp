import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { PURPOSES, dayOf, type ImportLine, type TextRow, type Texts } from './model'
import { PreferenceCatalogue } from './PreferenceCatalogue'
import { SenderSettings } from './SenderSettings'
import { CrmPage } from './shared'

const TONES = { brouillon: 'neutral', presente: 'good', remplace: 'neutral', retire: 'critical' } as const

/** Textes d'accord et reprise d'un ancien fichier (E251). */
export function CrmConfigPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const texts = useHereQuery<Texts>('crm/consent-texts')
  const [creating, setCreating] = useState(false)
  return (
    <CrmPage title={t('menu.crm.config')} subtitle={t('crm.configHelp')} loading={texts.isPending && !!establishmentId} error={texts.error}>
      {texts.data && (
        <>
          <section className="space-y-4">
            <CardTitle action={<Button variant={creating ? 'secondary' : 'primary'} onClick={() => setCreating(!creating)}>{t(creating ? 'common.cancel' : 'crm.newText')}</Button>}>{t('crm.texts')}</CardTitle>
            <p className="text-sm text-neutral-600">{t('crm.textsHelp')}</p>
            {creating && <TextForm entities={texts.data.entities} onDone={() => setCreating(false)} />}
            {texts.data.texts.length === 0 && !creating && <p>{t('crm.noTextYet')}</p>}
            <ul className="divide-y">{texts.data.texts.map((row) => <TextLine key={row.id} row={row} entities={texts.data.entities} />)}</ul>
          </section>
          <SenderSettings />
          <PreferenceCatalogue />
          <Import />
          <Rebuild />
        </>
      )}
    </CrmPage>
  )
}

function TextLine({ row, entities }: { row: TextRow; entities: Texts['entities'] }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const path = `crm/consent-texts/${row.id}`
  const act = useOrgMutation<unknown, 'publish' | 'withdraw'>((name) => ({ path: `${path}/${name}`, here: true, body: { revision: row.revision } }))
  const remove = useOrgMutation(() => ({ path: `${path}?revision=${row.revision}`, method: 'DELETE', body: undefined, here: true }))
  const busy = act.isPending || remove.isPending
  const ask = (question: string, run: () => void) => { if (window.confirm(t(question))) run() }
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{t(`preferences.purposes.${row.purpose}`)}</strong> <span>{t(`languages.${row.language}`)}</span>
        <Badge tone={TONES[row.state]}>{t(`crm.textStates.${row.state}`)}</Badge>
        {row.version && row.published_at && <span className="text-sm text-neutral-600">{t('crm.versionOf', { version: row.version, date: dayOf(row.published_at) })}</span>}
      </p>
      <p className="whitespace-pre-line">{row.body}</p>
      <p className="text-sm text-neutral-600">{t('crm.sentBy', { names: row.senders.map((s) => s.name).join(', ') })}</p>
      {editing && <TextForm row={row} entities={entities} onDone={() => setEditing(false)} />}
      <div className="flex flex-wrap gap-2">
        {row.state === 'brouillon' && (
          <>
            <Button variant="primary" disabled={busy || editing} onClick={() => ask('crm.confirmPublish', () => act.mutate('publish'))}>{t('crm.publish')}</Button>
            <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'crm.edit')}</Button>
            <Button disabled={busy} onClick={() => ask('crm.confirmDelete', () => remove.mutate(undefined))}>{t('crm.delete')}</Button>
          </>
        )}
        {row.state === 'presente' && <Button disabled={busy} onClick={() => ask('crm.confirmStop', () => act.mutate('withdraw'))}>{t('crm.stop')}</Button>}
      </div>
      <ErrorMessage error={act.error ?? remove.error} />
    </li>
  )
}

function TextForm({ row, entities, onDone }: { row?: TextRow; entities: Texts['entities']; onDone: () => void }) {
  const { t } = useTranslation()
  const [purpose, setPurpose] = useState<string>(row?.purpose ?? 'offres')
  const [language, setLanguage] = useState(row?.language ?? 'fr')
  const [body, setBody] = useState(row?.body ?? '')
  const [senders, setSenders] = useState<string[]>(row?.senders.map((s) => s.id) ?? (entities.length === 1 ? [entities[0].id] : []))
  const save = useOrgMutation(() => (row
    ? { path: `crm/consent-texts/${row.id}`, method: 'PUT', here: true, body: { body, legal_entity_ids: senders, revision: row.revision } }
    : { path: 'crm/consent-texts', here: true, body: { purpose, language, body, legal_entity_ids: senders } }), onDone)
  return (
    <form className="form-grid" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      {!row && (
        <>
          <Select label={t('crm.purpose')} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            {PURPOSES.map((p) => <option key={p} value={p}>{t(`preferences.purposes.${p}`)}</option>)}
          </Select>
          <Select label={t('crm.language')} value={language} onChange={(e) => setLanguage(e.target.value)}>
            {['fr', 'en'].map((code) => <option key={code} value={code}>{t(`languages.${code}`)}</option>)}
          </Select>
        </>
      )}
      <label className="space-y-1.5">
        <span className="block text-sm font-medium text-neutral-700">{t('crm.body')}</span>
        <textarea className="control min-h-32" required maxLength={2000} value={body} onChange={(e) => setBody(e.target.value)} />
      </label>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium text-neutral-700">{t('crm.senders')}</legend>
        {entities.map((e) => (
          <label key={e.id} className="flex gap-2">
            <input type="checkbox" checked={senders.includes(e.id)} onChange={() => setSenders(senders.includes(e.id) ? senders.filter((x) => x !== e.id) : [...senders, e.id])} /> {e.name}
          </label>
        ))}
        <p className="text-sm text-neutral-600">{t('crm.sendersHelp')}</p>
      </fieldset>
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending || senders.length === 0 || !body.trim()}>{t('crm.saveDraft')}</Button>
    </form>
  )
}

/** Rien n'est perdu : l'historique se relit dans les autres modules (RG-PRF-07). */
function Rebuild() {
  const { t } = useTranslation()
  const run = useOrgMutation(() => ({ path: 'crm/history/rebuild', here: true }))
  return (
    <section className="space-y-3">
      <CardTitle action={<Button disabled={run.isPending || run.isSuccess} onClick={() => run.mutate(undefined)}>{t('profiles.rebuild')}</Button>}>{t('profiles.historyOfHotel')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('profiles.rebuildHelp')}</p>
      {run.isSuccess && <p role="status">{t('profiles.rebuilding')}</p>}
      <ErrorMessage error={run.error} />
    </section>
  )
}

function Import() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const run = useMutation({
    mutationFn: (confirm: boolean) => {
      const form = new FormData()
      form.set('file', file as File)
      form.set('confirm', String(confirm))
      return upload<ImportLine[]>('crm/consents/import', { organisationId, establishmentId }, form)
    },
    onSuccess: (_lines, confirm) => (confirm ? client.invalidateQueries({ queryKey: ['org', organisationId] }) : undefined),
  })
  const ready = run.data?.filter((l) => l.status === 'a_reprendre').length ?? 0
  const refused = run.data?.filter((l) => l.status === 'refuse') ?? []
  const done = run.isSuccess && run.variables
  return (
    <section className="space-y-4">
      <CardTitle>{t('crm.import')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('crm.importHelp')}</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); run.mutate(false) }}>
        <Field label={t('crm.importFile')} type="file" accept=".csv,text/csv" required onChange={(e) => { setFile(e.target.files?.[0] ?? null); run.reset() }} />
        <Button type="submit" disabled={!file || run.isPending}>{t('crm.importCheck')}</Button>
      </form>
      <ErrorMessage error={run.error} />
      {run.data && <p role="status">{t(done ? 'crm.importDone' : 'crm.importReady', { ready, refused: refused.length })}</p>}
      {refused.length > 0 && <ul className="text-sm">{refused.map((l) => <li key={l.line}>{t('crm.importLine', { line: l.line, contact: l.contact, message: l.message })}</li>)}</ul>}
      {run.data && !done && ready > 0 && <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate(true)}>{t('crm.importConfirm', { count: ready })}</Button>}
    </section>
  )
}

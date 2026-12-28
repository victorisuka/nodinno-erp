import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { isoToday, type SocialProfile, type SocialTopic, type Template } from './model'

/** Profil social : rien ne s'applique sans la validation d'une personne (H7). */
export function SocialRules() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const profile = useHereQuery<SocialProfile>('hr/social-profile')
  const add = useOrgMutation<SocialProfile, Record<string, unknown>>((body) => ({ path: 'hr/social-profile', here: true, body }), () => setEditing(''))
  const withdraw = useOrgMutation<SocialProfile, string>((id) => ({ path: `hr/social-rules/${id}/withdraw`, here: true }))
  const label = (topic: SocialTopic) => t(`hr.social.rules.${topic.code}`)
  const live = (topic: SocialTopic) => topic.rows.filter((r) => !r.withdrawn)
  return (
    <section className="space-y-4">
      <CardTitle>{profile.data ? t('hr.social.titleOf', { country: profile.data.country }) : t('hr.social.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.social.help')}</p>
      {profile.isPending && <Loading />}
      <ErrorMessage error={profile.error ?? withdraw.error} />
      {profile.data && [...new Set(profile.data.rules.map((r) => r.theme))].map((theme) => (
        <section key={theme} className="space-y-1">
          <h3 className="font-medium">{t(`hr.social.themes.${theme}`)}</h3>
          <ul className="divide-y">
            {profile.data.rules.filter((topic) => topic.theme === theme).map((topic) => (
              <li key={topic.code} className="space-y-3 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p><strong>{label(topic)}</strong> {live(topic).length === 0 && <Badge tone="warning">{t('hr.social.unset')}</Badge>}</p>
                  <Button aria-label={t('hr.social.setNamed', { name: label(topic) })} onClick={() => { add.reset(); setEditing(editing === topic.code ? '' : topic.code) }}>{t(editing === topic.code ? 'common.cancel' : 'hr.social.set')}</Button>
                </div>
                <ul className="space-y-1 text-sm">
                  {live(topic).map((r) => (
                    <li key={r.id} className="flex flex-wrap items-center gap-2">
                      <span><strong>{r.value}</strong> · {showDates(r.valid_to ? t('hr.fromTo', { start: r.valid_from, end: r.valid_to }) : t('hr.since', { start: r.valid_from }))} · {r.legal_entity || t('hr.social.everywhere')} · {t('hr.social.validatedBy', { name: r.validated_by, source: r.source })}</span>
                      <Button aria-label={t('hr.social.withdrawNamed', { name: label(topic) })} disabled={withdraw.isPending} onClick={() => withdraw.mutate(r.id)}>{t('hr.social.withdraw')}</Button>
                    </li>
                  ))}
                </ul>
                {live(topic).length === 0 && topic.proposal && <p className="text-sm text-neutral-600">{t('hr.social.proposal', topic.proposal)}</p>}
                {editing === topic.code && (
                  <div className="card">
                    <Form submit={t('hr.social.validate')} pending={add.isPending} error={add.error}
                      onSubmit={(v) => add.mutate({ ...v, code: topic.code, value: Number(v.value), legal_entity_id: v.legal_entity_id || null })}>
                      <Field name="value" type="number" min={topic.minimum} max={topic.maximum} label={t('hr.social.value')} defaultValue={topic.proposal?.value} required />
                      <Field name="valid_from" type="date" label={t('hr.social.validFrom')} defaultValue={isoToday()} required />
                      <Field name="source" label={t('hr.social.source')} defaultValue={topic.proposal?.source} maxLength={300} required />
                      <Select name="legal_entity_id" label={t('hr.social.scope')} defaultValue="">
                        <option value="">{t('hr.social.everywhere')}</option>
                        {profile.data.legal_entities.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                      </Select>
                    </Form>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </section>
  )
}

/** Modèles de documents : l'ERP n'en fournit aucun texte (14.2). */
export function Templates() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const list = useHereQuery<Template[]>('hr/templates')
  const save = useOrgMutation<Template[], object>((body) => ({ path: 'hr/templates', method: 'PUT', here: true, body }), () => setEditing(''))
  const label = (row: Template) => t(`hr.templates.targets.${row.target}`)
  return (
    <section className="space-y-4">
      <CardTitle>{t('hr.templates.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.templates.help')}</p>
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.target} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p><strong>{label(row)}</strong> {row.version === 0 && <Badge>{t('hr.templates.empty')}</Badge>}</p>
              <Button aria-label={t('hr.templates.editNamed', { name: label(row) })} onClick={() => { save.reset(); setEditing(editing === row.target ? '' : row.target) }}>{t(editing === row.target ? 'common.cancel' : row.version ? 'hr.edit' : 'hr.templates.write')}</Button>
            </div>
            {editing === row.target && (
              <form className="card space-y-4" aria-label={label(row)} onSubmit={(e) => { e.preventDefault(); const v = new FormData(e.currentTarget); save.mutate({ target: row.target, version: row.version, title: v.get('title'), body: v.get('body') }) }}>
                <Field name="title" label={t('hr.templates.name')} defaultValue={row.title} maxLength={120} required />
                <label className="block space-y-1.5"><span className="block text-sm font-medium text-neutral-700">{t('hr.templates.body')}</span>
                  <textarea name="body" className="control min-h-72" defaultValue={row.body} maxLength={60000} required />
                </label>
                <p className="text-sm text-neutral-600">{t('hr.templates.fields')} <span className="break-words font-mono">{row.fields_known.map((f) => `{{${f}}}`).join(' ')}</span></p>
                <ErrorMessage error={save.error} />
                <Button type="submit" disabled={save.isPending}>{t('hr.save')}</Button>
              </form>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

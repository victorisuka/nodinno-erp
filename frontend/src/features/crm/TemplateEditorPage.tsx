import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { carried, emptyContent, SEND_CHANNELS, type SendChannel, type Contents, type Language, type Template } from './campaigns'
import { MessageEditor } from './MessageEditor'
import { MessagePreview } from './MessagePreview'
import { PURPOSES, dayOf } from './model'
import { CrmPage } from './shared'

/** Un modèle : son brouillon, et la version que les campagnes reprennent (E244). */
export function TemplateEditorPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { establishmentId } = useOrganisation()
  const source = useHereQuery<Template>(`crm/mail-templates/${id}`, !!id)
  const row = source.data
  return (
    <CrmPage title={id ? row?.name ?? t('menu.crm.templates') : t('campaigns.newTemplate')} back="/modeles-messages"
      loading={!!id && source.isPending && !!establishmentId} error={source.error}>
      {(!id || row) && <div><Editor key={id ?? 'new'} row={row} /></div>}
    </CrmPage>
  )
}

function Editor({ row }: { row?: Template }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [name, setName] = useState(row?.name ?? '')
  const [purpose, setPurpose] = useState<string>(row?.purpose ?? 'offres')
  const [channel, setChannel] = useState<SendChannel>(row?.channel ?? 'email')
  const [contents, setContents] = useState<Contents>(row?.contents ?? { fr: emptyContent() })
  const [language, setLanguage] = useState<Language>(row && !row.contents.fr ? 'en' : 'fr')
  const [saved, setSaved] = useState(row && JSON.stringify([row.name, row.contents]))
  const now = JSON.stringify([name, contents])
  const save = useOrgMutation<Template, void>(() => (row
    ? { path: `crm/mail-templates/${row.id}`, method: 'PUT', here: true, body: { version: row.version, name, contents } }
    : { path: 'crm/mail-templates', here: true, body: { name, purpose, channel, contents } }), (made) => {
    setSaved(now)
    if (!row) navigate(`/modeles-messages/${made.id}`, { replace: true })
  })
  const act = useOrgMutation<Template, 'publish' | 'archive'>((step) => ({ path: `crm/mail-templates/${row?.id}/${step}`, here: true, body: { version: row?.version } }),
    (made) => { if (made.status === 'archive') navigate('/modeles-messages') })
  const busy = save.isPending || act.isPending
  const open = !row || row.status === 'actif'
  const content = contents[language]
  return (
    <form className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <section className="card space-y-4">
        <Field label={t('campaigns.templateName')} value={name} required maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} />
        {row ? <p>{t('campaigns.purpose')} : {t(`preferences.purposes.${row.purpose}`)} · {t(`preferences.channels.${row.channel}`)}</p> : (
          <>
          <Select label={t('campaigns.channel')} value={channel} onChange={(e) => { const next = e.target.value as SendChannel; setChannel(next); setContents(carried(contents, next)) }}>
            {SEND_CHANNELS.map((c) => <option key={c} value={c}>{t(`preferences.channels.${c}`)}</option>)}
          </Select>
          <Select label={t('campaigns.purpose')} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            {PURPOSES.map((p) => <option key={p} value={p}>{t(`preferences.purposes.${p}`)}</option>)}
          </Select>
          </>
        )}
        <MessageEditor channel={channel} contents={contents} onChange={setContents} language={language} onLanguage={setLanguage} />
      </section>
      <section className="card space-y-4 lg:sticky lg:top-4">
        <CardTitle>{t('campaigns.preview')}</CardTitle>
        {content ? <MessagePreview channel={channel} purpose={purpose} language={language} content={content} /> : <p>{t('campaigns.notWritten')}</p>}
        {row?.number && row.published_at && <Badge tone="good">{t('campaigns.versionOf', { number: row.number, date: dayOf(row.published_at) })}</Badge>}
        <ErrorMessage error={save.error ?? act.error} />
        {open && (
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant={row ? 'secondary' : 'primary'} disabled={busy || !name.trim()}>{t('campaigns.save')}</Button>
            {row && <Button variant="primary" disabled={busy || saved !== now} onClick={() => act.mutate('publish')}>{t('campaigns.publish')}</Button>}
            {row && <Button disabled={busy} onClick={() => { if (window.confirm(t('campaigns.archiveConfirm'))) act.mutate('archive') }}>{t('campaigns.archive')}</Button>}
          </div>
        )}
        {row && open && saved !== now && <p className="text-sm text-neutral-600">{t('campaigns.saveFirst')}</p>}
        {row && <p className="text-sm text-neutral-600">{t('campaigns.publishHelp')}</p>}
      </section>
    </form>
  )
}

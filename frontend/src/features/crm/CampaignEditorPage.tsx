import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { carried, emptyContent, SEND_CHANNELS, type Campaign, type CampaignOptions, type Contents, type Language, type SendChannel } from './campaigns'
import { MessageEditor } from './MessageEditor'
import { MessagePreview } from './MessagePreview'
import { PURPOSES } from './model'
import { OfferFields } from './OfferFields'
import { CrmPage } from './shared'

/** À qui, quoi, et le message à côté tel qu'il sera lu (E242). */
export function CampaignEditorPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { establishmentId } = useOrganisation()
  const options = useHereQuery<CampaignOptions>('crm/campaigns/options')
  const source = useHereQuery<Campaign>(`crm/campaigns/${id}`, !!id)
  const ready = !!options.data && (!id || !!source.data)
  return (
    <CrmPage title={t(id ? 'campaigns.edit' : 'campaigns.new')} back={id ? `/campagnes/${id}` : '/campagnes'}
      loading={!ready && !!establishmentId && !options.error && !source.error} error={options.error ?? source.error}>
      {ready && options.data && <div><Editor key={id ?? 'new'} options={options.data} start={source.data} /></div>}
    </CrmPage>
  )
}

function Editor({ options, start }: { options: CampaignOptions; start?: Campaign }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const main = options.language as Language
  const [version] = useState(start?.version)
  const [name, setName] = useState(start?.name ?? '')
  const [purpose, setPurpose] = useState<string>(start?.purpose ?? 'offres')
  const [channel, setChannel] = useState<SendChannel>(start?.channel ?? 'email')
  const [segmentId, setSegmentId] = useState(start?.segment_id ?? '')
  const [listId, setListId] = useState(start?.list_id ?? '')
  const [templateId, setTemplateId] = useState(start?.template_version_id ?? '')
  const [contents, setContents] = useState<Contents>(start?.contents ?? { [main]: emptyContent() })
  const [language, setLanguage] = useState<Language>(main)
  const [offer, setOffer] = useState({ offer: start?.offer ?? '', offer_conditions: start?.offer_conditions ?? '', offer_until: start?.offer_until ?? null as string | null })
  const segment = options.segments.find((s) => s.id === segmentId)
  const templates = options.templates.filter((row) => row.channel === channel)
  const body = { name, purpose, channel, segment_id: segmentId || null, list_id: listId || null, template_version_id: templateId || null, contents, ...offer }
  const save = useOrgMutation<Campaign, void>(() => (start
    ? { path: `crm/campaigns/${start.id}`, method: 'PUT', here: true, body: { ...body, version } }
    : { path: 'crm/campaigns', here: true, body }), (row) => navigate(`/campagnes/${row.id}`))
  const begin = (pk: string) => {
    const found = options.templates.find((row) => row.version_id === pk)
    if (found && !window.confirm(t('campaigns.replaceConfirm'))) return
    setTemplateId(pk)
    if (found) { setContents(found.contents); setPurpose(found.purpose) }
  }
  const content = contents[language]
  return (
    <form className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div className="space-y-4">
        <section className="card space-y-4">
          <CardTitle>{t('campaigns.who')}</CardTitle>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label={t('campaigns.name')} value={name} required maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} />
            <Select label={t('campaigns.purpose')} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
              {PURPOSES.map((p) => <option key={p} value={p}>{t(`preferences.purposes.${p}`)}</option>)}
            </Select>
            <Select label={t('campaigns.channel')} value={channel} onChange={(e) => { const next = e.target.value as SendChannel; setChannel(next); setContents(carried(contents, next)); setTemplateId('') }}>
              {SEND_CHANNELS.map((c) => <option key={c} value={c}>{t(`preferences.channels.${c}`)}</option>)}
            </Select>
            <Select label={t('campaigns.segment')} value={segmentId} onChange={(e) => { setSegmentId(e.target.value); setListId('') }}>
              <option value="">{t('campaigns.chooseSegment')}</option>
              {options.segments.map((s) => <option key={s.id} value={s.id}>{t('campaigns.sized', { name: s.name, count: s.size ?? 0 })}</option>)}
            </Select>
            {!!segment?.lists.length && (
              <Select label={t('campaigns.members')} value={listId} onChange={(e) => setListId(e.target.value)}>
                <option value="">{t('campaigns.onLaunch')}</option>
                {segment.lists.map((l) => <option key={l.id} value={l.id}>{t('campaigns.sized', { name: l.name, count: l.size })}</option>)}
              </Select>
            )}
          </div>
          {options.segments.length === 0 && <p>{t('campaigns.noSegment')} <Link className="underline" to="/segments">{t('menu.crm.segments')}</Link></p>}
          <p className="text-sm text-neutral-600">{t('campaigns.consentHelp')}</p>
        </section>
        <section className="card space-y-4">
          <CardTitle>{t('campaigns.message')}</CardTitle>
          {templates.length > 0 && (
            <Select label={t('campaigns.template')} value={templateId} onChange={(e) => begin(e.target.value)}>
              <option value="">{t('campaigns.noTemplate')}</option>
              {templates.map((row) => <option key={row.version_id} value={row.version_id}>{row.name}</option>)}
            </Select>
          )}
          <MessageEditor channel={channel} contents={contents} onChange={setContents} language={language} onLanguage={setLanguage} />
        </section>
        <OfferFields offer={offer} onChange={setOffer} />
      </div>
      <section className="card space-y-4 lg:sticky lg:top-4">
        <CardTitle>{t('campaigns.preview')}</CardTitle>
        {content ? <MessagePreview channel={channel} purpose={purpose} language={language} content={content} offer={offer} code={start?.code} /> : <p>{t('campaigns.notWritten')}</p>}
        {channel === 'sms' && !options.sms_sender && <p className="text-sm text-amber-800">{t('campaigns.smsClosed')}</p>}
        {channel === 'email' && !options.sender && <p className="text-sm text-amber-800">{t('campaigns.noSender')}</p>}
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" disabled={!name.trim() || save.isPending}>{t('campaigns.save')}</Button>
          <Link className="self-center underline" to={start ? `/campagnes/${start.id}` : '/campagnes'}>{t('common.cancel')}</Link>
        </div>
      </section>
    </form>
  )
}

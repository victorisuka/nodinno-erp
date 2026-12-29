import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { AFTER, carried, emptyContent, purposeOf, SEND_CHANNELS, TRIGGERS, type Automation, type CampaignOptions, type Contents, type Language, type SendChannel, type Trigger } from './campaigns'
import { MessageEditor } from './MessageEditor'
import { MessagePreview, type Offered } from './MessagePreview'
import { OfferFields } from './OfferFields'
import { CrmPage } from './shared'

/** Quand il part, par où, et ce qu'il dit. */
export function AutomationEditorPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const [search] = useSearchParams()
  const { establishmentId } = useOrganisation()
  const options = useHereQuery<CampaignOptions>('crm/campaigns/options')
  const source = useHereQuery<Automation>(`crm/automations/${id}`, !!id)
  const trigger = source.data?.trigger ?? TRIGGERS.find((x) => x === search.get('pour')) ?? 'sejour'
  const ready = !!options.data && (!id || !!source.data)
  return (
    <CrmPage title={t(`automations.triggers.${trigger}`)} subtitle={t(`automations.when.${trigger}`)} back={id ? `/messages-automatiques/${id}` : '/messages-automatiques'}
      loading={!ready && !!establishmentId && !options.error && !source.error} error={options.error ?? source.error}>
      {ready && options.data && <div><Editor key={id ?? trigger} trigger={trigger} options={options.data} start={source.data} /></div>}
    </CrmPage>
  )
}

function Editor({ trigger, options, start }: { trigger: Trigger; options: CampaignOptions; start?: Automation }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const main = options.language as Language
  const purpose = purposeOf(trigger)
  const [name, setName] = useState(start?.name ?? t(`automations.triggers.${trigger}`))
  const [channel, setChannel] = useState<SendChannel>(start?.channel ?? 'email')
  const [surveyId, setSurveyId] = useState(start?.survey_id ?? '')
  const [segmentId, setSegmentId] = useState(start?.segment_id ?? '')
  const [repeat, setRepeat] = useState(start?.repeat_days ? String(start.repeat_days) : '')
  const [templateId, setTemplateId] = useState(start?.template_version_id ?? '')
  const [contents, setContents] = useState<Contents>(start?.contents ?? { [main]: emptyContent() })
  const [language, setLanguage] = useState<Language>(main)
  const [offer, setOffer] = useState<Offered>({ offer: start?.offer ?? '', offer_conditions: start?.offer_conditions ?? '', offer_until: start?.offer_until ?? null })
  const surveys = options.surveys.filter((s) => s.variant === trigger)
  const templates = options.templates.filter((row) => row.channel === channel && row.purpose === purpose)
  const body = {
    name, channel, survey_id: surveyId || null, segment_id: segmentId || null, repeat_days: repeat ? Number(repeat) : null, template_version_id: templateId || null, contents, ...offer,
  }
  const save = useOrgMutation<Automation, void>(() => (start
    ? { path: `crm/automations/${start.id}`, method: 'PUT', here: true, body: { ...body, version: start.version } }
    : { path: 'crm/automations', here: true, body: { ...body, trigger } }), (row) => navigate(`/messages-automatiques/${row.id}`))
  const begin = (pk: string) => {
    const found = templates.find((row) => row.version_id === pk)
    if (found && !window.confirm(t('campaigns.replaceConfirm'))) return
    setTemplateId(pk)
    if (found) setContents(found.contents)
  }
  const content = contents[language]
  return (
    <form className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div className="space-y-4">
        <section className="card space-y-4">
          <CardTitle>{t('automations.rule')}</CardTitle>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label={t('automations.name')} value={name} required maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} />
            <Select label={t('campaigns.channel')} value={channel} onChange={(e) => { const next = e.target.value as SendChannel; setChannel(next); setContents(carried(contents, next)); setTemplateId('') }}>
              {SEND_CHANNELS.map((c) => <option key={c} value={c}>{t(`preferences.channels.${c}`)}</option>)}
            </Select>
            {AFTER.includes(trigger) && (
              <Select label={t('automations.survey')} value={surveyId} onChange={(e) => setSurveyId(e.target.value)}>
                <option value="">{t('automations.chooseSurvey')}</option>
                {surveys.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </Select>
            )}
            {trigger === 'retour' && (
              <>
                <Select label={t('campaigns.segment')} value={segmentId} onChange={(e) => setSegmentId(e.target.value)}>
                  <option value="">{t('campaigns.chooseSegment')}</option>
                  {options.segments.map((s) => <option key={s.id} value={s.id}>{t('campaigns.sized', { name: s.name, count: s.size ?? 0 })}</option>)}
                </Select>
                <Field label={t('automations.repeatDays')} type="number" min={30} max={730} value={repeat} onChange={(e) => setRepeat(e.target.value)} />
              </>
            )}
          </div>
          {AFTER.includes(trigger) && surveys.length === 0 && <p>{t('automations.noSurvey')} <Link className="underline" to="/questionnaires">{t('surveys.title')}</Link></p>}
          <p className="text-sm text-neutral-600">{t('automations.consentHelp', { purpose: t(`preferences.purposes.${purpose}`) })}</p>
        </section>
        <section className="card space-y-4">
          <CardTitle>{t('campaigns.message')}</CardTitle>
          {templates.length > 0 && (
            <Select label={t('campaigns.template')} value={templateId} onChange={(e) => begin(e.target.value)}>
              <option value="">{t('campaigns.noTemplate')}</option>
              {templates.map((row) => <option key={row.version_id} value={row.version_id}>{row.name}</option>)}
            </Select>
          )}
          {AFTER.includes(trigger) && <p className="text-sm text-neutral-600">{t('automations.linkAdded')}</p>}
          <MessageEditor channel={channel} contents={contents} onChange={setContents} language={language} onLanguage={setLanguage} />
        </section>
        {!AFTER.includes(trigger) && <OfferFields offer={offer} onChange={setOffer} />}
      </div>
      <section className="card space-y-4 lg:sticky lg:top-4">
        <CardTitle>{t('campaigns.preview')}</CardTitle>
        {content ? <MessagePreview channel={channel} trigger={trigger} purpose={purpose} language={language} content={content} offer={offer} code={start?.code} /> : <p>{t('campaigns.notWritten')}</p>}
        {!(channel === 'sms' ? options.sms_sender : options.sender) && <p className="text-sm text-amber-800">{t(channel === 'sms' ? 'campaigns.smsClosed' : 'campaigns.noSender')}</p>}
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" disabled={!name.trim() || save.isPending}>{t('campaigns.save')}</Button>
          <Link className="self-center underline" to={start ? `/messages-automatiques/${start.id}` : '/messages-automatiques'}>{t('common.cancel')}</Link>
        </div>
      </section>
    </form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { TONES, type Automation, type Figures } from './campaigns'
import { MessageCard } from './MessageCard'
import { moment } from './model'
import { ReportFigures } from './ReportFigures'
import { CrmPage } from './shared'
import { TestSend } from './TestSend'

/** Une version d'un message automatique : la préparer, l'activer, lire son bilan. */
export function AutomationPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const navigate = useNavigate()
  const path = `crm/automations/${id}`
  const found = useHereQuery<Automation>(path)
  const a = found.data
  const manages = canHere('campaign_template.manage')
  const copy = useOrgMutation<Automation, void>(() => ({ path: `${path}/copy`, here: true }), (row) => navigate(`/messages-automatiques/${row.id}/modifier`))
  return (
    <CrmPage title={a?.name ?? t('menu.crm.automations')} subtitle={a && t(`automations.triggers.${a.trigger}`)} back="/messages-automatiques"
      loading={found.isPending && !!establishmentId} error={found.error ?? copy.error}
      actions={manages && a && a.status !== 'brouillon' && <Button disabled={copy.isPending} onClick={() => copy.mutate()}>{t('automations.newVersion')}</Button>}>
      {a && (
        <>
          <Summary a={a} path={path} manages={manages} />
          {a.launched_at && <Report a={a} path={path} />}
          {a.status === 'brouillon' && manages && <Activate a={a} path={path} />}
          <MessageCard c={a} trigger={a.trigger} />
        </>
      )}
    </CrmPage>
  )
}

function Summary({ a, path, manages }: { a: Automation; path: string; manages: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const act = useOrgMutation<Automation, 'reopen' | 'pause' | 'resume' | 'stop'>((name) => ({ path: `${path}/${name}`, here: true, body: { version: a.version } }))
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', here: true, body: { version: a.version } }), () => navigate('/messages-automatiques'))
  const busy = act.isPending || remove.isPending
  const ask = (question: string, run: () => void) => { if (window.confirm(t(question))) run() }
  const facts = [
    [t('automations.versionLabel'), String(a.number)],
    [t('campaigns.channel'), t(`preferences.channels.${a.channel}`)],
    [t('automations.survey'), a.survey],
    [t('campaigns.segment'), a.segment],
    [t('automations.repeat'), a.repeat_days && t('automations.days', { count: a.repeat_days })],
    [t('automations.start'), a.scheduled_at && moment(a.scheduled_at)],
    [t('automations.end'), a.finished_at && moment(a.finished_at)],
    [t('campaigns.code'), a.code],
    [t('campaigns.offer'), a.offer && [a.offer, a.offer_conditions, t('campaigns.validUntil', { date: showDates(a.offer_until ?? '') })].join(' · ')],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-3">
      <p className="flex flex-wrap items-center gap-2"><Badge tone={a.status === 'en_cours' ? 'good' : TONES[a.status]}>{t(`automations.statuses.${a.status}`)}</Badge></p>
      <p className="text-sm text-neutral-600">{t(`automations.when.${a.trigger}`)}</p>
      {a.note && <p className="text-amber-800">{t(`automations.notes.${a.note}`)}</p>}
      {a.in_outage && <p className="text-amber-800" role="status">{t('campaigns.outage')}</p>}
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {facts.map(([label, value]) => <div key={label}><dt className="text-sm text-neutral-600">{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {manages && (
        <div className="flex flex-wrap gap-2">
          {a.status === 'brouillon' && (
            <>
              <LinkButton to={`/messages-automatiques/${a.id}/modifier`}>{t('campaigns.edit')}</LinkButton>
              <Button variant="danger" disabled={busy} onClick={() => ask('campaigns.deleteConfirm', () => remove.mutate(undefined))}>{t('campaigns.delete')}</Button>
            </>
          )}
          {a.status === 'programmee' && <Button disabled={busy} onClick={() => act.mutate('reopen')}>{t('campaigns.reopen')}</Button>}
          {a.status === 'en_cours' && <Button disabled={busy} onClick={() => act.mutate('pause')}>{t('campaigns.pause')}</Button>}
          {a.status === 'suspendue' && <Button variant="primary" disabled={busy} onClick={() => act.mutate('resume')}>{t('automations.resume')}</Button>}
          {(a.status === 'en_cours' || a.status === 'suspendue') && <Button variant="danger" disabled={busy} onClick={() => ask('automations.stopConfirm', () => act.mutate('stop'))}>{t('campaigns.stop')}</Button>}
        </div>
      )}
      <ErrorMessage error={act.error ?? remove.error} />
    </section>
  )
}

function Activate({ a, path }: { a: Automation; path: string }) {
  const { t } = useTranslation()
  const [later, setLater] = useState(false)
  const [at, setAt] = useState('')
  const act = useOrgMutation<Automation, void>(() => ({ path: `${path}/activate`, here: true, body: { version: a.version, starts_at: later ? new Date(at).toISOString() : null } }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('automations.activate')}</CardTitle>
      <TestSend c={a} path={path} />
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (window.confirm(t('automations.activateConfirm'))) act.mutate() }}>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium text-neutral-700">{t('automations.start')}</legend>
          <label className="flex gap-2"><input type="radio" name="when" checked={!later} onChange={() => setLater(false)} /> {t('automations.now')}</label>
          <label className="flex gap-2"><input type="radio" name="when" checked={later} onChange={() => setLater(true)} /> {t('campaigns.later')}</label>
        </fieldset>
        {later && <Field label={t('campaigns.at')} type="datetime-local" required value={at} onChange={(e) => setAt(e.target.value)} />}
        <p className="text-sm text-neutral-600">{t('automations.startHelp')}</p>
        <Button type="submit" variant="primary" disabled={act.isPending}>{t('automations.activate')}</Button>
        <ErrorMessage error={act.error} />
      </form>
    </section>
  )
}

function Report({ a, path }: { a: Automation; path: string }) {
  const { t } = useTranslation()
  const report = useHereQuery<Figures>(`${path}/report`)
  if (!report.data) return <ErrorMessage error={report.error} />
  return (
    <>
      <ReportFigures c={a} r={report.data} action={<Button disabled={report.isFetching} onClick={() => report.refetch()}>{t('campaigns.refresh')}</Button>} />
      {a.survey_id && <p><Link className="underline" to={`/questionnaires/${a.survey_id}`}>{t('automations.seeAnswers')}</Link></p>}
    </>
  )
}

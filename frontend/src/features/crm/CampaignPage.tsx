import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { LANGUAGES, share, STEPS, TONES, type Audience, type Campaign, type CampaignReport, type Language } from './campaigns'
import { MessagePreview } from './MessagePreview'
import { moment } from './model'
import { CrmPage } from './shared'

const EVERY = 20_000

/** Une campagne : le décompte, l'envoi, puis son bilan (E242, E243). */
export function CampaignPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const navigate = useNavigate()
  const [moving, setMoving] = useState(false)
  const campaign = useHereQuery<Campaign>(`crm/campaigns/${id}`, true, moving ? EVERY : undefined)
  const c = campaign.data
  // Pendant l'envoi, l'écran suit seul ce qui part.
  const runs = c?.status === 'en_cours'
  if (runs !== moving && c) setMoving(runs)
  const creates = canHere('campaign.create')
  const copy = useOrgMutation<Campaign, void>(() => ({ path: `crm/campaigns/${id}/copy`, here: true }), (row) => navigate(`/campagnes/${row.id}/modifier`))
  return (
    <CrmPage title={c?.name ?? t('menu.crm.campaigns')} subtitle={c && t(`preferences.purposes.${c.purpose}`)} back="/campagnes"
      loading={campaign.isPending && !!establishmentId} error={campaign.error}
      actions={creates && c && <Button disabled={copy.isPending} onClick={() => copy.mutate()}>{t('campaigns.copy')}</Button>}>
      {c && (
        <>
          <Summary c={c} creates={creates} />
          {c.launched_at ? <Report c={c} moving={runs} /> : <Counts c={c} />}
          {c.status === 'brouillon' && creates && <Send c={c} />}
          <Message c={c} />
        </>
      )}
    </CrmPage>
  )
}

type Move = 'reopen' | 'pause' | 'resume' | 'stop'

function Summary({ c, creates }: { c: Campaign; creates: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const path = `crm/campaigns/${c.id}`
  const act = useOrgMutation<Campaign, Move>((name) => ({ path: `${path}/${name}`, here: true, body: { version: c.version } }))
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', here: true, body: { version: c.version } }), () => navigate('/campagnes'))
  const busy = act.isPending || remove.isPending
  const ask = (question: string, run: () => void) => { if (window.confirm(t(question))) run() }
  const facts = [
    [t('campaigns.segment'), c.segment && (c.list ? `${c.segment} (${c.list})` : c.segment)],
    [t('campaigns.date'), c.scheduled_at && moment(c.launched_at ?? c.scheduled_at)],
    [t('campaigns.finished'), c.finished_at && moment(c.finished_at)],
    [t('campaigns.code'), c.code],
    [t('campaigns.author'), c.author],
    [t('campaigns.offer'), c.offer && [c.offer, c.offer_conditions, t('campaigns.validUntil', { date: showDates(c.offer_until ?? '') })].join(' · ')],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={TONES[c.status]}>{t(`campaigns.statuses.${c.status}`)}</Badge>
        {c.approved && <span className="text-sm text-neutral-600">{t('campaigns.approved')}</span>}
      </p>
      {c.note && <p className="text-amber-800">{t(`campaigns.notes.${c.note}`)}</p>}
      {c.in_outage && <p className="text-amber-800" role="status">{t('campaigns.outage')}</p>}
      {c.status === 'a_approuver' && <p>{t('campaigns.waitsApproval')}</p>}
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {facts.map(([label, value]) => <div key={label}><dt className="text-sm text-neutral-600">{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {creates && (
        <div className="flex flex-wrap gap-2">
          {c.status === 'brouillon' && (
            <>
              <LinkButton to={`/campagnes/${c.id}/modifier`}>{t('campaigns.edit')}</LinkButton>
              <Button variant="danger" disabled={busy} onClick={() => ask('campaigns.deleteConfirm', () => remove.mutate())}>{t('campaigns.delete')}</Button>
            </>
          )}
          {(c.status === 'a_approuver' || c.status === 'programmee') && <Button disabled={busy} onClick={() => act.mutate('reopen')}>{t('campaigns.reopen')}</Button>}
          {c.status === 'en_cours' && <Button disabled={busy} onClick={() => act.mutate('pause')}>{t('campaigns.pause')}</Button>}
          {c.status === 'suspendue' && <Button variant="primary" disabled={busy} onClick={() => act.mutate('resume')}>{t('campaigns.resume')}</Button>}
          {(c.status === 'en_cours' || c.status === 'suspendue') && <Button variant="danger" disabled={busy} onClick={() => ask('campaigns.stopConfirm', () => act.mutate('stop'))}>{t('campaigns.stop')}</Button>}
        </div>
      )}
      <ErrorMessage error={act.error ?? remove.error} />
    </section>
  )
}

function Steps({ audience }: { audience: Audience }) {
  const { t } = useTranslation()
  const most = Math.max(1, audience.vises)
  return (
    <ol className="space-y-2">
      {STEPS.map((step) => (
        <li key={step} className="grid grid-cols-[minmax(0,14rem)_1fr_4rem] items-center gap-3 text-sm">
          <span className={step === 'retenus' ? 'font-semibold' : undefined}>{t(`campaigns.steps.${step}`)}</span>
          <span aria-hidden="true" className="h-3 rounded-r bg-brand-600" style={{ width: `${(100 * audience[step]) / most}%` }} />
          <strong className="text-right tabular-nums">{audience[step].toLocaleString('fr-FR')}</strong>
        </li>
      ))}
    </ol>
  )
}

function Counts({ c }: { c: Campaign }) {
  const { t } = useTranslation()
  const audience = useHereQuery<Audience>(`crm/campaigns/${c.id}/audience`, !!c.segment_id)
  return (
    <section className="space-y-3">
      <CardTitle action={c.segment_id && <Button disabled={audience.isFetching} onClick={() => audience.refetch()}>{t('campaigns.recount')}</Button>}>{t('campaigns.audience')}</CardTitle>
      {!c.segment_id && <p>{t('campaigns.chooseSegment')}</p>}
      <ErrorMessage error={audience.error} />
      {audience.data && <Steps audience={audience.data} />}
      <p className="text-sm text-neutral-600">{t('campaigns.audienceHelp')}</p>
      {audience.data && audience.data.retenus > c.approval_over && <p>{t('campaigns.needsApproval', { count: c.approval_over })}</p>}
    </section>
  )
}

function Send({ c }: { c: Campaign }) {
  const { t } = useTranslation()
  const [later, setLater] = useState(false)
  const [at, setAt] = useState('')
  const test = useOrgMutation<{ email: string }, Language>((language) => ({ path: `crm/campaigns/${c.id}/test`, here: true, body: { language }, reads: true }))
  const submit = useOrgMutation<Campaign, void>(() => ({
    path: `crm/campaigns/${c.id}/submit`, here: true, body: { version: c.version, scheduled_at: later ? new Date(at).toISOString() : null },
  }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('campaigns.sending')}</CardTitle>
      <div className="space-y-2">
        <p className="text-sm text-neutral-600">{t('campaigns.testHelp')}</p>
        <div className="flex flex-wrap gap-2">
          {LANGUAGES.filter((code) => c.contents[code]).map((code) => <Button key={code} disabled={test.isPending} onClick={() => test.mutate(code)}>{t('campaigns.test', { language: t(`languages.${code}`) })}</Button>)}
        </div>
        {test.data && <p role="status">{t('campaigns.tested', { email: test.data.email })}</p>}
        <ErrorMessage error={test.error} />
      </div>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (window.confirm(t('campaigns.submitConfirm'))) submit.mutate() }}>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium text-neutral-700">{t('campaigns.date')}</legend>
          <label className="flex gap-2"><input type="radio" name="when" checked={!later} onChange={() => setLater(false)} /> {t('campaigns.now')}</label>
          <label className="flex gap-2"><input type="radio" name="when" checked={later} onChange={() => setLater(true)} /> {t('campaigns.later')}</label>
        </fieldset>
        {later && <Field label={t('campaigns.at')} type="datetime-local" required value={at} onChange={(e) => setAt(e.target.value)} />}
        <p className="text-sm text-neutral-600">{t('campaigns.hoursHelp')}</p>
        <Button type="submit" variant="primary" disabled={submit.isPending}>{t('campaigns.submit')}</Button>
        <ErrorMessage error={submit.error} />
      </form>
    </section>
  )
}

function Report({ c, moving }: { c: Campaign; moving: boolean }) {
  const { t } = useTranslation()
  const report = useHereQuery<CampaignReport>(`crm/campaigns/${c.id}/report`, true, moving ? EVERY : undefined)
  const r = report.data
  if (!r) return <ErrorMessage error={report.error} />
  const of = (count: number, whole: number) => [count.toLocaleString('fr-FR'), share(count, whole)].filter(Boolean).join(' · ')
  const figures: [string, string][] = [
    ['sent', r.sent.toLocaleString('fr-FR')], ['delivered', of(r.delivered, r.sent)], ['bounced', of(r.bounced, r.sent)], ['clicks', of(r.clicks, r.delivered)],
    ['withdrawals', of(r.withdrawals, r.delivered)], ['complaints', of(r.complaints, r.delivered)], ['bookings', r.bookings.toLocaleString('fr-FR')],
  ]
  if (r.queued) figures.push(['queued', r.queued.toLocaleString('fr-FR')])
  if (r.dropped) figures.push(['dropped', r.dropped.toLocaleString('fr-FR')])
  return (
    <>
      <section className="space-y-4">
        <CardTitle action={<Button disabled={report.isFetching} onClick={() => report.refetch()}>{t('campaigns.refresh')}</Button>}>{t('campaigns.report')}</CardTitle>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          {figures.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{t(`campaigns.figures.${name}`)}</dt><dd className="text-xl font-semibold tabular-nums">{value}</dd></div>)}
        </dl>
        <p className="text-sm text-neutral-600">{t('campaigns.reportHelp', { code: c.code })}</p>
      </section>
      <section className="space-y-3">
        <CardTitle>{t('campaigns.audienceAtLaunch')}</CardTitle>
        <Steps audience={r.audience} />
        {r.skipped.length > 0 && (
          <>
            <h3 className="font-medium">{t('campaigns.skipped')}</h3>
            <ul className="text-sm">{r.skipped.map((row) => <li key={row.reason}>{t(`campaigns.reasons.${row.reason}`)} : <strong>{row.count}</strong></li>)}</ul>
          </>
        )}
      </section>
    </>
  )
}

function Message({ c }: { c: Campaign }) {
  const { t } = useTranslation()
  const written = LANGUAGES.filter((code) => c.contents[code])
  const [language, setLanguage] = useState<Language>(c.contents[c.language as Language] ? (c.language as Language) : written[0])
  const content = c.contents[language]
  return (
    <section className="space-y-3">
      <CardTitle action={written.length > 1 && (
        <div className="flex gap-2">{written.map((code) => <Button key={code} aria-pressed={code === language} variant={code === language ? 'primary' : 'secondary'} onClick={() => setLanguage(code)}>{t(`languages.${code}`)}</Button>)}</div>
      )}>{t('campaigns.message')}</CardTitle>
      {content ? <MessagePreview purpose={c.purpose} language={language} content={content} code={c.code}
        offer={{ offer: c.offer, offer_conditions: c.offer_conditions, offer_until: c.offer_until }} /> : <p>{t('campaigns.notWritten')}</p>}
    </section>
  )
}

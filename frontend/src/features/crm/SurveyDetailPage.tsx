import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { openPdf } from '@/features/socle/billing'
import { AnswerList } from './AnswerList'
import { share } from './campaigns'
import { CrmPage } from './shared'
import { SurveyForm } from './SurveyForm'
import { decimal, signed, SURVEY_TONES, type Results, type Survey } from './surveys'

const PERIODS = [3, 6, 12, 24]

/** Un questionnaire : ses questions, son affiche, et ce que les clients en disent. */
export function SurveyDetailPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const found = useHereQuery<Survey>(`crm/surveys/${id}`)
  const [editing, setEditing] = useState(false)
  const s = found.data
  const manages = canHere('guest_review.manage')
  const activate = useOrgMutation<Survey, void>(() => ({ path: `crm/surveys/${id}/activate`, here: true, body: { version: s?.version } }))
  const archive = useOrgMutation<null, void>(() => ({ path: `crm/surveys/${id}/archive`, here: true, body: { version: s?.version } }), () => navigate('/questionnaires'))
  const copy = useOrgMutation<Survey, void>(() => ({ path: `crm/surveys/${id}/copy`, here: true }), (row) => navigate(`/questionnaires/${row.id}`))
  const poster = useMutation({ mutationFn: () => openPdf(`crm/surveys/${id}/poster`, { organisationId, establishmentId }) })
  const busy = activate.isPending || archive.isPending || copy.isPending
  const ask = (question: string, run: () => void) => { if (window.confirm(t(question))) run() }
  return (
    <CrmPage title={s?.name ?? t('surveys.title')} subtitle={s && t(`surveys.variants.${s.variant}`)} back="/questionnaires" loading={found.isPending && !!establishmentId} error={found.error}>
      {s && (
        <>
          <section className="space-y-4">
            <p><Badge tone={SURVEY_TONES[s.status]}>{t(`surveys.statuses.${s.status}`)}</Badge></p>
            {editing ? <SurveyForm key={s.version} row={s} onDone={() => setEditing(false)} /> : (
              <>
                <p className="text-sm text-neutral-600">{t('surveys.alwaysAsked')}</p>
                <ol className="list-decimal pl-5">{s.themes.map((x, rank) => <li key={rank}>{[x.fr, x.en].filter(Boolean).join(' / ') || t('surveys.toWrite')}</li>)}</ol>
                {s.review_url && <p className="text-sm [overflow-wrap:anywhere]">{t('surveys.sendsTo', { url: s.review_url })}</p>}
              </>
            )}
            <div className="flex flex-wrap gap-2">
              {manages && s.status === 'brouillon' && !editing && <Button variant="primary" disabled={busy} onClick={() => ask('surveys.activateConfirm', () => activate.mutate())}>{t('surveys.activate')}</Button>}
              {s.status === 'actif' && <Button disabled={poster.isPending} onClick={() => poster.mutate()}>{t('surveys.poster')}</Button>}
              {manages && s.status !== 'archive' && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'surveys.edit')}</Button>}
              {manages && <Button disabled={busy} onClick={() => copy.mutate()}>{t('surveys.copy')}</Button>}
              {manages && s.status !== 'archive' && <Button disabled={busy} onClick={() => ask(s.status === 'brouillon' ? 'surveys.deleteConfirm' : 'surveys.archiveConfirm', () => archive.mutate())}>{t(s.status === 'brouillon' ? 'surveys.delete' : 'surveys.archive')}</Button>}
            </div>
            {s.status === 'actif' && <p className="text-sm text-neutral-600">{t('surveys.posterHelp')}</p>}
            <ErrorMessage error={activate.error ?? archive.error ?? copy.error ?? poster.error} />
          </section>
          {s.status !== 'brouillon' && <Score id={id} />}
          {s.status !== 'brouillon' && <AnswerList survey={id} />}
        </>
      )}
    </CrmPage>
  )
}

function Score({ id }: { id: string }) {
  const { t } = useTranslation()
  const [months, setMonths] = useState(12)
  const results = useHereQuery<Results>(`crm/surveys/${id}/results?months=${months}`)
  const r = results.data
  return (
    <section className="space-y-4">
      <CardTitle>{t('surveys.results')}</CardTitle>
      <Select label={t('surveys.period')} value={months} onChange={(e) => setMonths(Number(e.target.value))}>
        {PERIODS.map((n) => <option key={n} value={n}>{t('surveys.lastMonths', { count: n })}</option>)}
      </Select>
      <ErrorMessage error={results.error} />
      {r && (
        <>
          <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <div>
              <dt className="text-sm text-neutral-600">{t('surveys.score')}</dt>
              <dd className="text-3xl font-semibold tabular-nums">{signed(r.score)}</dd>
              {r.weak && r.count > 0 && <dd><Badge tone="warning">{t('surveys.weak')}</Badge></dd>}
            </div>
            <div><dt className="text-sm text-neutral-600">{t('surveys.answers')}</dt><dd className="text-3xl font-semibold tabular-nums">{r.count.toLocaleString('fr-FR')}</dd></div>
            <div><dt className="text-sm text-neutral-600">{t('surveys.rate')}</dt><dd className="text-3xl font-semibold tabular-nums">{share(r.answered, r.delivered) || '–'}</dd><dd className="text-sm text-neutral-600">{t('surveys.rateOf', { answered: r.answered, count: r.delivered })}</dd></div>
          </dl>
          <p className="text-sm text-neutral-600">{t('surveys.scoreHelp', { high: share(r.promoters, r.count) || '0 %', low: share(r.detractors, r.count) || '0 %' })}</p>
          <ul className="space-y-2">
            {r.themes.map((x) => (
              <li key={x.label} className="grid grid-cols-[minmax(0,10rem)_1fr_4rem] items-center gap-3 text-sm">
                <span>{x.label}</span>
                <span aria-hidden="true" className="h-3 rounded-r bg-brand-600" style={{ width: `${20 * (x.average ?? 0)}%` }} />
                <strong className="text-right tabular-nums">{x.average === null ? '–' : t('surveys.outOf5', { note: decimal(x.average) })}</strong>
              </li>
            ))}
          </ul>
          {r.months.length > 1 && (
            <table className="w-full text-sm">
              <thead><tr className="text-left"><th scope="col">{t('surveys.month')}</th><th scope="col" className="text-right">{t('surveys.answers')}</th><th scope="col" className="text-right">{t('surveys.score')}</th></tr></thead>
              <tbody>
                {r.months.map((m) => (
                  <tr key={m.month} className="border-t border-neutral-200"><th scope="row" className="py-1 text-left font-normal">{new Date(m.month).toLocaleDateString('fr-FR', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</th><td className="text-right tabular-nums">{m.count}</td><td className="text-right tabular-nums">{signed(m.score)}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  )
}

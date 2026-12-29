import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { moment, type Page } from './model'
import { OpinionActions } from './OpinionActions'
import { Pager } from './shared'
import type { Answer } from './surveys'

/** Réponses des clients, les plus récentes d'abord. */
export function AnswerList({ survey }: { survey?: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [low, setLow] = useState(false)
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<Answer>>(`crm/survey-responses?${new URLSearchParams({ page: String(page), ...(survey && { survey }), ...(low && { low: 'true' }) })}`)
  return (
    <section className="space-y-3">
      <CardTitle>{t('surveys.answers')}</CardTitle>
      <label className="flex gap-2"><input type="checkbox" checked={low} onChange={() => { setLow(!low); setPage(1) }} /> {t('reviews.onlyLow')}</label>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('reviews.noAnswer')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-2 py-3">
            <p className="flex flex-wrap items-center gap-2">
              <Badge tone={row.score >= 9 ? 'good' : row.score <= 6 ? 'critical' : 'neutral'}>{t('reviews.outOf10', { score: row.score })}</Badge>
              {row.customer_id && canHere('customer_profile.view') ? <Link className="underline" to={`/historique-clients/${row.customer_id}`}>{row.customer}</Link> : row.customer || row.signature || t('reviews.anonymous')}
              <span className="text-sm text-neutral-600">{moment(row.created_at)}{!survey && ` · ${row.survey}`}{!row.by_link && ` · ${t('reviews.byCode')}`}</span>
            </p>
            {row.themes.some((x) => x.note) && <p className="text-sm text-neutral-600">{row.themes.filter((x) => x.note).map((x) => `${x.label} ${x.note}/5`).join(' · ')}</p>}
            {row.comment && <p className="whitespace-pre-line [overflow-wrap:anywhere]">{row.comment}</p>}
            <OpinionActions row={row} path={`crm/survey-responses/${row.id}`} />
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

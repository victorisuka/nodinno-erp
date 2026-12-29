import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { AnswerList } from './AnswerList'
import type { Page } from './model'
import { OpinionActions } from './OpinionActions'
import { NewReview, ReviewAnswer, ReviewImport } from './ReviewForms'
import { CrmPage, Pager } from './shared'
import { decimal, type PlatformRow, type Review } from './surveys'

/** Ce que les clients disent : réponses aux questionnaires et avis publics (section 9). */
export function ReviewsPage() {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <CrmPage title={t('menu.crm.reviews')} subtitle={t('reviews.help')} actions={<LinkButton to="/questionnaires">{t('surveys.title')}</LinkButton>}>
      <div role="group" aria-label={t('menu.crm.reviews')} className="flex flex-wrap gap-2">
        <Button aria-pressed={!open} variant={open ? 'secondary' : 'primary'} onClick={() => setOpen(false)}>{t('reviews.answersTab')}</Button>
        <Button aria-pressed={open} variant={open ? 'primary' : 'secondary'} onClick={() => setOpen(true)}>{t('reviews.publicTab')}</Button>
      </div>
      {open ? <PublicReviews /> : <AnswerList />}
    </CrmPage>
  )
}

function PublicReviews() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [waiting, setWaiting] = useState(false)
  const [page, setPage] = useState(1)
  const [adding, setAdding] = useState<'' | 'one' | 'file'>('')
  const summary = useHereQuery<PlatformRow[]>('crm/reviews/summary')
  const list = useHereQuery<Page<Review>>(`crm/reviews?${new URLSearchParams({ page: String(page), ...(waiting && { waiting: 'true' }) })}`)
  const manages = canHere('guest_review.manage')
  const toggle = (what: 'one' | 'file') => setAdding(adding === what ? '' : what)
  return (
    <>
      <section className="space-y-4">
        <CardTitle>{t('reviews.byPlatform')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('reviews.platformHelp')}</p>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          {summary.data?.map((p) => <div key={`${p.platform}/${p.scale}`}><dt className="text-sm text-neutral-600">{p.platform}</dt><dd className="text-xl font-semibold tabular-nums">{decimal(p.average)}/{p.scale}</dd><dd className="text-sm">{t('reviews.count', { count: p.count })}</dd></div>)}
        </dl>
        {manages && (
          <div className="flex flex-wrap gap-2">
            <Button aria-expanded={adding === 'one'} onClick={() => toggle('one')}>{t(adding === 'one' ? 'common.cancel' : 'reviews.add')}</Button>
            <Button aria-expanded={adding === 'file'} onClick={() => toggle('file')}>{t(adding === 'file' ? 'common.cancel' : 'reviews.import')}</Button>
          </div>
        )}
        {adding === 'one' && <NewReview onDone={() => setAdding('')} />}
        {adding === 'file' && <ReviewImport />}
      </section>
      <section className="space-y-3">
        <CardTitle>{t('reviews.publicTab')}</CardTitle>
        <label className="flex gap-2"><input type="checkbox" checked={waiting} onChange={() => { setWaiting(!waiting); setPage(1) }} /> {t('reviews.onlyWaiting')}</label>
        <ErrorMessage error={list.error} />
        {list.data?.results.length === 0 && <p>{t('reviews.none')}</p>}
        <ul className="divide-y">
          {list.data?.results.map((row) => (
            <li key={row.id} className="space-y-2 py-3">
              <p><strong>{row.platform} {decimal(row.rating)}/{row.scale}</strong> <span className="text-sm text-neutral-600">{[showDates(row.published_on), row.author, row.customer].filter(Boolean).join(' · ')}</span></p>
              {row.body && <p className="whitespace-pre-line [overflow-wrap:anywhere]">{row.body}</p>}
              {row.url && <p className="text-sm"><a className="underline" href={row.url} target="_blank" rel="noopener noreferrer">{t('reviews.see')}</a></p>}
              {row.answer && <div className="rounded bg-neutral-100 p-3 text-sm"><p className="text-neutral-600">{t('reviews.ourAnswer')} {row.answered_on && showDates(row.answered_on)}</p><p className="whitespace-pre-line">{row.answer}</p></div>}
              {manages && !row.hidden && <ReviewAnswer key={row.answered_on} row={row} />}
              <OpinionActions row={row} path={`crm/reviews/${row.id}`} />
            </li>
          ))}
        </ul>
        {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
      </section>
    </>
  )
}

import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { useParams, useSearchParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Button, ErrorMessage, Field, LinkButton, Page } from '@/components/ui'
import i18n, { english } from '@/i18n'
import { NOTES, SCORES, type PublicSurvey } from './surveys'

/** Le questionnaire du client, sans compte : une note, trois thèmes, un mot (E253). */
export function PublicSurveyPage() {
  const [search, setSearch] = useSearchParams()
  const lang = search.get('lang') === 'en' ? 'en' : 'fr'
  useEffect(() => {
    document.documentElement.lang = lang
    return () => { document.documentElement.lang = 'fr' }
  }, [lang])
  return (
    <I18nextProvider i18n={lang === 'en' ? english : i18n}>
      <Questions lang={lang} onSwitch={() => setSearch(lang === 'en' ? {} : { lang: 'en' }, { replace: true })} />
    </I18nextProvider>
  )
}

function Questions({ lang, onSwitch }: { lang: string; onSwitch: () => void }) {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const path = `crm/public/surveys/${encodeURIComponent(token)}`
  const extraHeaders = { 'Accept-Language': lang }
  const [score, setScore] = useState<number | null>(null)
  const [notes, setNotes] = useState<(number | null)[]>([null, null, null])
  const [comment, setComment] = useState('')
  const [signature, setSignature] = useState('')
  const shown = useQuery({ queryKey: ['survey', token, lang], queryFn: () => request<PublicSurvey>(path, { extraHeaders }), retry: false, refetchOnWindowFocus: false })
  const send = useMutation({ mutationFn: () => request<{ review_url: string }>(path, { method: 'POST', extraHeaders, body: { score, notes, comment, signature } }) })
  const s = shown.data
  const closed = [shown.error, send.error].some((e) => e instanceof ApiError && e.code === 'LIEN_INVALIDE')
  return (
    <Page title={s ? s.hotel : t('survey.title')}>
      <button type="button" className="text-sm underline" lang={lang === 'en' ? 'fr' : 'en'} onClick={onSwitch}>{t('survey.otherLanguage')}</button>
      {shown.isPending && <p role="status">{t('common.loading')}</p>}
      {closed ? <p role="alert">{t('survey.closed')}</p> : <ErrorMessage error={shown.error ?? send.error} />}
      {send.isSuccess && (
        <div role="status" className="space-y-4">
          <p className="text-lg font-semibold">{t('survey.thanks')}</p>
          {send.data.review_url && (
            <>
              <p>{t('survey.publish')}</p>
              <LinkButton className="min-h-12 w-full" to={send.data.review_url} rel="noopener noreferrer">{t('survey.publishNow')}</LinkButton>
            </>
          )}
        </div>
      )}
      {s?.answered && !send.isSuccess && !closed && <p>{t('survey.already')}</p>}
      {s && !s.answered && !send.isSuccess && !closed && (
        <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); send.mutate() }}>
          <p>{t(`survey.intro.${s.variant}`)}</p>
          <fieldset className="space-y-2">
            <legend className="font-semibold">{t('survey.recommend')}</legend>
            <div className="grid grid-cols-6 gap-2 sm:grid-cols-11">
              {SCORES.map((n) => <Choice key={n} name="score" value={n} chosen={score === n} onChoose={() => setScore(n)} />)}
            </div>
            <p className="flex justify-between text-sm text-neutral-600"><span>{t('survey.no')}</span><span>{t('survey.yes')}</span></p>
          </fieldset>
          {s.themes.map((label, rank) => (
            <fieldset key={label} className="space-y-2">
              <legend className="font-semibold">{label}</legend>
              <div className="grid grid-cols-5 gap-2">
                {NOTES.map((n) => <Choice key={n} name={`note-${rank}`} value={n} chosen={notes[rank] === n} onChoose={() => setNotes(notes.map((x, i) => (i === rank ? n : x)))} />)}
              </div>
              <p className="flex justify-between text-sm text-neutral-600"><span>{t('survey.bad')}</span><span>{t('survey.good')}</span></p>
              {notes[rank] !== null && <button type="button" className="text-sm underline" onClick={() => setNotes(notes.map((x, i) => (i === rank ? null : x)))}>{t('survey.noOpinion')}</button>}
            </fieldset>
          ))}
          <label className="block space-y-1.5">
            <span className="block font-semibold">{t('survey.comment')}</span>
            <textarea className="control min-h-28" maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} />
          </label>
          {!s.personal && <Field label={t('survey.signature')} maxLength={150} autoComplete="off" value={signature} onChange={(e) => setSignature(e.target.value)} />}
          <p className="text-sm text-neutral-600">{t(s.personal ? 'survey.privacy' : 'survey.privacyCode')}</p>
          <Button type="submit" variant="primary" className="min-h-12 w-full" disabled={score === null || send.isPending}>{t('survey.send')}</Button>
        </form>
      )}
    </Page>
  )
}

function Choice({ name, value, chosen, onChoose }: { name: string; value: number; chosen: boolean; onChoose: () => void }) {
  return (
    <label className={`flex min-h-12 cursor-pointer items-center justify-center rounded border text-lg tabular-nums has-focus-visible:ring-2 has-focus-visible:ring-brand-600 ${chosen ? 'border-brand-600 bg-brand-600 font-semibold text-white' : 'border-neutral-300'}`}>
      <input type="radio" className="sr-only" name={name} value={value} checked={chosen} onChange={onChoose} />{value}
    </label>
  )
}

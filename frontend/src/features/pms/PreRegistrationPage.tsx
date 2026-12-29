import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { useParams, useSearchParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage, Field, Form, Page } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { Questions } from '@/features/crm/Questions'
import { Wishes } from '@/features/crm/Wishes'
import { complete, toSend, type Answers, type Birthday } from '@/features/crm/model'
import i18n, { english } from '@/i18n'
import { DOCUMENTS } from './documents'

type Public = components['schemas']['PublicPreRegistration']

/** En anglais, le mois est écrit : 05/01 se lirait « 1er mai » aux États-Unis. */
const written = (day: string) => new Date(`${day}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

/** Page du client, sans compte : son lien n'ouvre que sa réservation (6.10). */
export function PreRegistrationPage() {
  const [search, setSearch] = useSearchParams()
  const lang = search.get('lang') === 'en' ? 'en' : 'fr'
  useEffect(() => {
    document.documentElement.lang = lang
    return () => { document.documentElement.lang = 'fr' }
  }, [lang])
  return (
    <I18nextProvider i18n={lang === 'en' ? english : i18n}>
      <GuestForm lang={lang} onSwitch={() => setSearch(lang === 'en' ? {} : { lang: 'en' }, { replace: true })} />
    </I18nextProvider>
  )
}

function GuestForm({ lang, onSwitch }: { lang: 'fr' | 'en'; onSwitch: () => void }) {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const path = `pms/public/pre-registration/${encodeURIComponent(token)}`
  // Le serveur suit cette langue pour le type de chambre et les erreurs de saisie.
  const extraHeaders = { 'Accept-Language': lang }
  const stay = useQuery({
    queryKey: ['pre-registration', token, lang], queryFn: () => request<Public>(path, { extraHeaders }), retry: false,
    placeholderData: keepPreviousData,
  })
  const [answers, setAnswers] = useState<Answers>({})
  const [chosen, setChosen] = useState<string[]>([])
  const [birthday, setBirthday] = useState<Partial<Birthday>>({})
  const wishes = stay.data?.wishes
  const questions = stay.data?.consents ?? []
  const send = useMutation({
    mutationFn: (v: Record<string, string>) => request<null>(path, {
      method: 'POST',
      extraHeaders,
      body: {
        first_name: v.first_name, last_name: v.last_name, birth_date: v.birth_date || null, nationality: v.nationality,
        document_type: v.document_type, document_number: v.document_number, document_valid_until: v.document_valid_until || null,
        document_country: v.document_country, arrival_time: v.arrival_time || null, preferences: v.preferences,
        ...(wishes && { wishes: chosen, birthday: complete(birthday) }),
        ...(questions.length > 0 && { consents: toSend(questions, answers) }),
      },
    }),
  })
  const s = stay.data
  const date = (day: string) => (lang === 'en' ? written(day) : day)
  const closed = [stay.error, send.error].some((e) => e instanceof ApiError && e.code === 'LIEN_INVALIDE')
  return (
    <Page title={s ? s.hotel : t('preRegistration.title')}>
      <button type="button" className="text-sm underline" lang={lang === 'en' ? 'fr' : 'en'} onClick={onSwitch}>{t('preRegistration.otherLanguage')}</button>
      {stay.isPending && <p role="status">{t('common.loading')}</p>}
      {closed ? <p role="alert">{t('preRegistration.closed')}</p> : <ErrorMessage error={stay.error} />}
      {s && <p>{t('preRegistration.stay', { arrival: date(s.arrival), departure: date(s.departure), type: s.room_type })}</p>}
      {send.isSuccess && <p role="status" className="rounded border border-emerald-600 bg-emerald-50 p-3">{t('preRegistration.thanks')}</p>}
      {s && !send.isSuccess && (
        <>
          <p className="text-sm">{t(s.submitted ? 'preRegistration.again' : 'preRegistration.intro')}</p>
          <Form onSubmit={send.mutate} pending={send.isPending} error={closed ? null : send.error} submit={t('preRegistration.submit')}>
            <Field name="first_name" label={t('profile.firstName')} autoComplete="given-name" required maxLength={150} />
            <Field name="last_name" label={t('profile.lastName')} autoComplete="family-name" required maxLength={150} />
            <Field name="birth_date" type="date" label={t('preRegistration.birthDate')} autoComplete="bday" />
            <Field name="nationality" label={t('preRegistration.nationality')} placeholder="CD" pattern="[A-Za-z]{2}" maxLength={2} />
            <Select name="document_type" label={t('preRegistration.documentType')}>
              {DOCUMENTS.map((d) => <option key={d} value={d}>{t(`preRegistration.documents.${d}`)}</option>)}
            </Select>
            <Field name="document_number" label={t('preRegistration.documentNumber')} autoComplete="off" required maxLength={50} />
            <Field name="document_valid_until" type="date" label={t('preRegistration.validUntil')} />
            <Field name="document_country" label={t('preRegistration.documentCountry')} placeholder="CD" pattern="[A-Za-z]{2}" maxLength={2} />
            <Field name="arrival_time" type="time" label={t('booking.expectedArrival')} />
            <Field name="preferences" label={t('preRegistration.preferences')} maxLength={500} />
            <p className="text-sm text-neutral-600">{t('preRegistration.privacy')}</p>
            {wishes && <Wishes asked={wishes} chosen={chosen} onChoose={setChosen} birthday={birthday} onBirthday={setBirthday} />}
            {questions.length > 0 && (
              <div className="space-y-4 border-t border-neutral-200 pt-4">
                <p className="text-sm">{t('preferences.free')}</p>
                <Questions questions={questions} answers={answers} onChange={setAnswers} />
              </div>
            )}
          </Form>
        </>
      )}
    </Page>
  )
}

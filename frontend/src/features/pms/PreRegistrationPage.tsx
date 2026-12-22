import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage, Field, Form, Page } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { DOCUMENTS } from './documents'

type Public = components['schemas']['PublicPreRegistration']


/** Page du client, sans compte : son lien n'ouvre que sa réservation (6.10). */
export function PreRegistrationPage() {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const path = `pms/public/pre-registration/${encodeURIComponent(token)}`
  const stay = useQuery({ queryKey: ['pre-registration', token], queryFn: () => request<Public>(path), retry: false })
  const send = useMutation({
    mutationFn: (v: Record<string, string>) => request<null>(path, {
      method: 'POST',
      body: {
        first_name: v.first_name, last_name: v.last_name, birth_date: v.birth_date || null, nationality: v.nationality,
        document_type: v.document_type, document_number: v.document_number, document_valid_until: v.document_valid_until || null,
        document_country: v.document_country, arrival_time: v.arrival_time || null, preferences: v.preferences,
      },
    }),
  })
  const s = stay.data
  return (
    <Page title={s ? s.hotel : t('preRegistration.title')}>
      {stay.isPending && <p role="status">{t('common.loading')}</p>}
      <ErrorMessage error={stay.error} />
      {s && <p>{t('preRegistration.stay', { arrival: s.arrival, departure: s.departure, type: s.room_type })}</p>}
      {send.isSuccess && <p role="status" className="rounded border border-emerald-600 bg-emerald-50 p-3">{t('preRegistration.thanks')}</p>}
      {s && !send.isSuccess && (
        <>
          <p className="text-sm">{t(s.submitted ? 'preRegistration.again' : 'preRegistration.intro')}</p>
          <Form onSubmit={send.mutate} pending={send.isPending} error={send.error} submit={t('preRegistration.submit')}>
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
          </Form>
        </>
      )}
    </Page>
  )
}

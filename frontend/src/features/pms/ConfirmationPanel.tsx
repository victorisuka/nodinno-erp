import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { LanguageSelect } from '@/features/admin/shared'
import { openPdf } from '@/features/socle/billing'

type Schemas = components['schemas']
type Row = Schemas['Confirmation']
type Values = { send: boolean; email?: string }

/** Confirmation d'une réservation ou d'un groupe (6.2, 6.8) : voir, envoyer, suivre l'envoi. */
export function ConfirmationPanel({ target, id, confirmed }: { target: 'reservations' | 'groups'; id: string; confirmed: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const path = `pms/${target}/${id}/confirmations`
  const list = useHereQuery<Schemas['Confirmations']>(path)
  const [prices, setPrices] = useState<boolean | null>(null)
  const [language, setLanguage] = useState('')
  const [pdfError, setPdfError] = useState<unknown>(null)
  const show = (row: Row) => {
    setPdfError(null)
    openPdf(`pms/confirmations/${row.id}/pdf`, { organisationId, establishmentId }).catch(setPdfError)
  }
  const produce = useOrgMutation<Row, Values>((v) => ({
    path, here: true, body: { ...v, show_prices: prices ?? list.data?.default_prices, language },
  }))
  const retry = useOrgMutation<Row, string>((id) => ({ path: `pms/confirmations/${id}/retry`, here: true }))
  const data = list.data
  if (!data || (!confirmed && data.rows.length === 0)) return null
  const last = data.rows[0]
  return (
    <section className="space-y-2">
      <h2 className="font-medium">{t(`confirmation.titles.${target}`)}</h2>
      {target === 'groups' && <p className="text-sm">{t('confirmation.groupHelp')}</p>}
      {confirmed && last && !last.current && <p className="text-sm text-amber-700">{t(`confirmation.outdated.${target}`)}</p>}
      <ul className="text-sm">
        {data.rows.map((row) => (
          <li key={row.id}>
            <button type="button" className="underline" onClick={() => show(row)}>{new Date(row.created_at).toLocaleString()}</button>
            {' '}· {t(`confirmation.statuses.${row.status}`)}{row.email && ` · ${row.email}`}
            {row.language !== 'fr' && ` · ${t(`languages.${row.language}`)}`}
            {!row.with_prices && ` · ${t('confirmation.withoutPrices')}`}
            {row.status === 'en_attente' && !!row.attempts && ` · ${t('confirmation.attempts', { count: row.attempts })}`}
            {row.status === 'echec' && canHere('reservation.edit') && (
              <> · <button type="button" className="underline" onClick={() => retry.mutate(row.id)}>{t('confirmation.retry')}</button></>
            )}
          </li>
        ))}
      </ul>
      {confirmed && canHere('reservation.edit') && (
        <form className="space-y-2" onSubmit={(e) => {
          e.preventDefault()
          produce.mutate({ send: true, email: String(new FormData(e.currentTarget).get('email') ?? '') })
        }}>
          <Field name="email" type="email" required label={t(`confirmation.emails.${target}`)} defaultValue={data.default_email} />
          <LanguageSelect label={t('confirmation.language')} value={language || data.default_language} onChange={(e) => setLanguage(e.target.value)} />
          <label className="flex gap-2 text-sm">
            <input type="checkbox" checked={prices ?? data.default_prices} onChange={(e) => setPrices(e.target.checked)} /> {t('confirmation.showPrices')}
          </label>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={produce.isPending}>{t('confirmation.send')}</Button>
            <Button type="button" disabled={produce.isPending} onClick={() => produce.mutate({ send: false }, { onSuccess: show })}>{t('confirmation.view')}</Button>
          </div>
        </form>
      )}
      <ErrorMessage error={produce.error ?? retry.error ?? pdfError} />
    </section>
  )
}

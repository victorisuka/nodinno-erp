import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { FAMILIES } from './model'

type Row = components['schemas']['PreferenceType']

/** Catalogue des préférences : une valeur ajoutée se relit avant de servir (RG-PRE-01). */
export function PreferenceCatalogue() {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Row[]>('crm/preference-types')
  const add = useOrgMutation<Row, FormData>((form) => ({
    path: 'crm/preference-types', here: true,
    body: { family: form.get('family'), label: form.get('label'), label_en: form.get('label_en'), client_only: form.get('client_only') === 'on' },
  }), () => setAdding(false))
  const review = useOrgMutation<unknown, { code: string; approved: boolean }>(({ code, approved }) => ({ path: `crm/preference-types/${code}/review`, here: true, body: { approved } }))
  const accept = (row: Row) => { if (row.status !== 'proposee' || window.confirm(t('knowledge.catalogue.confirm', { label: row.label }))) review.mutate({ code: row.code, approved: true }) }
  const rows = list.data ?? []
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'knowledge.catalogue.add')}</Button>}>{t('knowledge.catalogue.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('knowledge.catalogue.help')}</p>
      {adding && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
          <Select name="family" label={t('knowledge.catalogue.family')}>{FAMILIES.map((f) => <option key={f} value={f}>{t(`preferences.families.${f}`)}</option>)}</Select>
          <Field name="label" label={t('knowledge.catalogue.label')} required maxLength={80} />
          <Field name="label_en" label={t('knowledge.catalogue.labelEn')} maxLength={80} />
          <label className="flex gap-2"><input type="checkbox" name="client_only" /> {t('knowledge.catalogue.clientOnly')}</label>
          <ErrorMessage error={add.error} />
          <Button type="submit" variant="primary" disabled={add.isPending}>{t('knowledge.catalogue.propose')}</Button>
        </form>
      )}
      <ErrorMessage error={list.error ?? review.error} />
      {FAMILIES.map((family) => (
        <details key={family} open={rows.some((row) => row.family === family && !row.provided)}>
          <summary className="cursor-pointer font-medium">{t(`preferences.families.${family}`)}</summary>
          <ul className="divide-y">
            {rows.filter((row) => row.family === family).map((row) => (
              <li key={row.code} className="flex flex-wrap items-center gap-2 py-2">
                <span className="min-w-40 flex-1">{row.label}</span>
                {row.client_only && <Badge>{t('knowledge.catalogue.onRequest')}</Badge>}
                {row.status !== 'active' && <Badge tone={row.status === 'proposee' ? 'info' : 'neutral'}>{t(`knowledge.catalogue.statuses.${row.status}`)}</Badge>}
                {row.status !== 'active' && <Button disabled={review.isPending} aria-label={t('knowledge.catalogue.acceptOf', { label: row.label })} onClick={() => accept(row)}>{t(row.status === 'proposee' ? 'knowledge.catalogue.accept' : 'knowledge.catalogue.restore')}</Button>}
                {row.status !== 'retiree' && <Button disabled={review.isPending} aria-label={t('knowledge.catalogue.retireOf', { label: row.label })} onClick={() => review.mutate({ code: row.code, approved: false })}>{t(row.status === 'proposee' ? 'knowledge.catalogue.reject' : 'knowledge.catalogue.retire')}</Button>}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  )
}

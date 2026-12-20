import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { SettingsForm, type Setting } from './SettingsForm'

type Sequence = components['schemas']['Sequence']

/** Onglet paramètres de la fiche établissement (E17), avec l'origine de chaque valeur. */
export function EstablishmentSettings({ id }: { id: string }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const path = `settings/establishments/${id}`
  const rows = useOrgQuery<Setting[]>(path, can('setting.view'))
  const save = useOrgMutation<Setting[], { values: Record<string, unknown> }>((change) => ({
    path,
    method: 'PATCH',
    body: { values: change.values },
  }))
  if (!can('setting.view')) return null
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('menu.settings')}</h2>
      {rows.data && (
        <SettingsForm
          key={rows.dataUpdatedAt}
          rows={rows.data}
          canEdit={can('setting.edit')}
          canLock={false}
          pending={save.isPending}
          error={rows.error ?? save.error}
          onSave={save.mutate}
        />
      )}
    </section>
  )
}

/** Onglet numérotation : format par type de pièce, prochain numéro. */
export function EstablishmentSequences({ id }: { id: string }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const path = `establishments/${id}/sequences`
  const rows = useOrgQuery<Sequence[]>(path, can('sequence.view'))
  const save = useOrgMutation<Sequence[], Record<string, string>>((values) => ({
    path,
    method: 'PATCH',
    body: { ...values, padding: Number(values.padding) },
  }))
  if (!can('sequence.view')) return null
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('sequences.title')}</h2>
      {rows.data?.length === 0 && <p>{t('sequences.none')}</p>}
      <ul className="divide-y">
        {rows.data?.map((row) => (
          <li key={row.document_type} className="py-2">
            {t(row.label)} · <code>{row.next}</code>
            <span className="block text-sm text-neutral-600">
              {t('sequences.detail', { period: row.period || '—', used: row.last_number })}
              {row.fiscal && ` · ${t('sequences.fiscal')}`}
            </span>
          </li>
        ))}
      </ul>
      {can('sequence.edit') && !!rows.data?.length && (
        <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
          <Select name="document_type" label={t('sequences.type')}>
            {rows.data.map((row) => (
              <option key={row.document_type} value={row.document_type}>
                {t(row.label)}
              </option>
            ))}
          </Select>
          <Field name="pattern" label={t('sequences.pattern')} required defaultValue={rows.data[0].pattern} />
          <Field name="padding" type="number" min={1} max={12} label={t('sequences.padding')}
            required defaultValue={rows.data[0].padding} />
        </Form>
      )}
    </section>
  )
}

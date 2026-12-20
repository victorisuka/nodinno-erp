import { useTranslation } from 'react-i18next'
import { useOrganisation, useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { SettingsForm, type Setting } from './SettingsForm'

/** Paramètres de l'organisation ; ses verrous s'imposent aux établissements. */
export function OrganisationSettingsPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const rows = useOrgQuery<Setting[]>('settings/organisation')
  const save = useOrgMutation<Setting[], { values: Record<string, unknown>; locks: Record<string, boolean> }>(
    (change) => ({ path: 'settings/organisation', method: 'PATCH', body: change }),
  )
  return (
    <AdminPage title={t('menu.settings')} loading={rows.isPending} error={rows.error}>
      {rows.data && (
        <SettingsForm
          key={rows.dataUpdatedAt}
          rows={rows.data}
          canEdit={can('organisation_setting.edit')}
          canLock={can('organisation_setting.edit')}
          pending={save.isPending}
          error={save.error}
          onSave={save.mutate}
        />
      )}
      {save.isSuccess && <p role="status">{t('settings.saved')}</p>}
    </AdminPage>
  )
}

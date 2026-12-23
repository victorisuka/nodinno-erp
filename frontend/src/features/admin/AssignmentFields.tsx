import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Field } from '@/components/ui'
import { useOrgQuery, type Establishment, type Role } from './api'
import { Select } from './shared'

/** Rôle et périmètre. Les établissements cochés sont remontés au formulaire. */
export function AssignmentFields({
  selected,
  onSelect,
}: {
  selected: string[]
  onSelect: (ids: string[]) => void
}) {
  const { t } = useTranslation()
  const roles = useOrgQuery<Role[]>('roles/assignable')
  const establishments = useOrgQuery<Establishment[]>('establishments')
  const [scope, setScope] = useState('etablissements')

  return (
    <>
      <Select name="role_id" label={t('admin.role')} required defaultValue="">
        <option value="" disabled>
          {t('admin.chooseRole')}
        </option>
        {roles.data?.map((role) => (
          <option key={role.id} value={role.id}>
            {role.name}
          </option>
        ))}
      </Select>
      <Select
        name="scope"
        label={t('admin.scope')}
        value={scope}
        onChange={(event) => setScope(event.target.value)}
      >
        <option value="etablissements">{t('admin.someEstablishments')}</option>
        <option value="organisation">{t('admin.wholeOrganisation')}</option>
      </Select>
      {scope === 'etablissements' && (
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">{t('admin.establishments')}</legend>
          {establishments.data?.length === 0 && <p>{t('admin.noEstablishment')}</p>}
          {establishments.data?.map((establishment) => (
            <label key={establishment.id} className="flex gap-2">
              <input
                type="checkbox"
                checked={selected.includes(establishment.id)}
                onChange={(event) =>
                  onSelect(
                    event.target.checked
                      ? [...selected, establishment.id]
                      : selected.filter((id) => id !== establishment.id),
                  )
                }
              />
              {establishment.name}
            </label>
          ))}
          <label className="flex gap-2">
            <input type="checkbox" name="include_children" />
            {t('admin.includeChildren')}
          </label>
        </fieldset>
      )}
      <Field name="valid_to" type="date" label={t('admin.until')} />
    </>
  )
}

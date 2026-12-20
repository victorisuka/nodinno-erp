import { useQueries } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { request } from '@/api/client'
import {
  useOrganisation,
  useOrgQuery,
  type Establishment,
  type Module,
  type ModuleState,
} from './api'
import { AdminPage } from './shared'

/** E18 : grille modules × établissements ; les actions sont sur la fiche établissement. */
export function ModulesPage() {
  const { t } = useTranslation()
  const { organisationId } = useOrganisation()
  const catalogue = useOrgQuery<Module[]>('modules')
  const places = useOrgQuery<Establishment[]>('establishments')
  const shown = (places.data ?? []).filter((p) => p.status !== 'ferme')
  const states = useQueries({
    queries: shown.map((place) => {
      const path = `establishments/${place.id}/modules`
      return {
        queryKey: ['org', organisationId, path],
        queryFn: () => request<ModuleState[]>(path, { organisationId }),
      }
    }),
  })
  const subscribed = catalogue.data?.filter((m) => m.subscribed) ?? []

  return (
    <AdminPage
      title={t('menu.modules')}
      loading={catalogue.isPending || places.isPending}
      error={catalogue.error ?? places.error}
    >
      {subscribed.length === 0 && <p>{t('moduleState.noneSubscribed')}</p>}
      <div className="overflow-x-auto">
        <table className="text-sm">
          <thead>
            <tr>
              <th className="p-1 text-left">{t('menu.modules')}</th>
              {shown.map((place) => (
                <th key={place.id} className="p-1 text-left">
                  <Link to={`/etablissements/${place.id}`} className="underline">
                    {place.code}
                  </Link>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {subscribed.map((module) => (
              <tr key={module.code} className="border-t">
                <th className="p-1 text-left font-normal">
                  {t(`modules.${module.code}`)}
                  {module.requires.length > 0 && (
                    <span className="block text-neutral-600">
                      {t('moduleState.requires', {
                        list: module.requires.map((c) => t(`modules.${c}`)).join(', '),
                      })}
                    </span>
                  )}
                  {module.ends_on && (
                    <span className="block text-neutral-600">
                      {t('moduleState.until', { date: module.ends_on })}
                    </span>
                  )}
                </th>
                {shown.map((place, index) => {
                  const cell = states[index]?.data?.find((s) => s.code === module.code)
                  return (
                    <td key={place.id} className="p-1">
                      {cell &&
                        (cell.compatible
                          ? t(`moduleState.${cell.state}`)
                          : t('moduleState.incompatible'))}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </AdminPage>
  )
}

import { useQuery } from '@tanstack/react-query'
import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate } from 'react-router'
import { ApiError, request } from '@/api/client'
import { ErrorMessage, Page } from '@/components/ui'
import { useActiveEstablishment, useChosen } from '@/features/account/store'
import type { Me } from '@/features/auth/api'
import { useLiveEvents } from '@/features/live/useLiveEvents'
import { Organisation, type Context } from './api'
import { Select } from './shared'

/** Fournit aux écrans l'organisation, l'établissement actif, les menus et les droits. */
export function RequireOrganisation({
  me,
  embedded = false,
  children,
}: {
  me: Me
  embedded?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation()
  const organisationId = useChosen(me)?.organisation_id
  const { byOrganisation, chooseEstablishment } = useActiveEstablishment()
  const establishmentId = organisationId ? (byOrganisation[organisationId] ?? null) : null
  const context = useQuery({
    queryKey: ['org', organisationId, 'me/context', establishmentId],
    queryFn: () => request<Context>('me/context', { organisationId, establishmentId }),
    enabled: !!organisationId,
  })
  const lost = context.error instanceof ApiError && context.error.status === 404
  useLiveEvents(context.data ? organisationId : undefined)
  useEffect(() => {
    // L'établissement choisi n'est plus accessible : on revient à l'organisation seule.
    if (lost && organisationId && establishmentId) chooseEstablishment(organisationId, null)
  }, [lost, organisationId, establishmentId, chooseEstablishment])

  if (!organisationId) return <Navigate to="/" replace />
  if (context.error instanceof ApiError && context.error.code === 'SESSION_EXPIREE') {
    return <Navigate to="/connexion" replace />
  }
  if (context.isPending) return <p role="status">{t('common.loading')}</p>
  if (!context.data) {
    const needsMfa = context.error instanceof ApiError && context.error.code === 'MFA_REQUISE'
    const content = (
      <>
        {needsMfa ? (
          <p role="alert">{t('home.mfaRequired')}</p>
        ) : (
          <ErrorMessage error={context.error} />
        )}
        {!embedded && (
          <Link to="/profil" className="underline">
            {t('profile.title')}
          </Link>
        )}
      </>
    )
    return embedded ? content : <Page title={t('app.name')}>{content}</Page>
  }
  const data = context.data
  const here = data.establishment?.permissions ?? []
  return (
    <Organisation
      value={{
        organisationId,
        membershipId: data.membership_id,
        can: (permission) => data.permissions.includes(permission),
        establishmentId: data.establishment?.id ?? null,
        establishments: data.establishments,
        menus: data.menus,
        canHere: (permission) => here.includes(permission),
      }}
    >
      {data.support && (
        // Bandeau permanent pendant une intervention de l'équipe Nodinno (spécifications 4.4).
        <p role="status" className="bg-amber-200 px-6 py-2 text-center text-sm font-medium">
          {t('support.banner', {
            level: t(`support.level.${data.support.level}`),
            date: new Date(data.support.ends_at).toLocaleString(),
          })}
        </p>
      )}
      {/* L'établissement actif reste visible en permanence (spécifications 11.5). */}
      {data.establishments.length > 0 && (
        <div className="mx-auto max-w-md px-6 pt-4">
          <Select
            label={t('context.establishment')}
            value={establishmentId ?? ''}
            onChange={(event) => chooseEstablishment(organisationId, event.target.value || null)}
          >
            <option value="">{t('context.none')}</option>
            {data.establishments.map((place) => (
              <option key={place.id} value={place.id}>
                {place.name}
                {place.status !== 'actif' && ` (${t(`establishmentStatus.${place.status}`)})`}
              </option>
            ))}
          </Select>
        </div>
      )}
      {children}
    </Organisation>
  )
}

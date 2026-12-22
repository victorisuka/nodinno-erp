import { useQuery } from '@tanstack/react-query'
import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Button, ErrorMessage, LinkButton, Loading, Page } from '@/components/ui'
import { useActiveEstablishment, useChosen } from '@/features/account/store'
import type { Me } from '@/features/auth/api'
import { useLiveEvents } from '@/features/live/useLiveEvents'
import { NotificationsBell } from '@/features/settings/NotificationsPage'
import { setDateFormat } from '@/lib/dates'
import { AppShell } from '@/features/shell/AppShell'
import { Organisation, type Context } from './api'

/** Fournit aux écrans l'organisation, l'établissement actif, les menus et les droits. */
export function RequireOrganisation({
  me,
  children,
}: {
  me: Me
  children: ReactNode
}) {
  const { t } = useTranslation()
  const chosen = useChosen(me)
  const organisationId = chosen?.organisation_id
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

  const home = { to: '/', label: t('shell.home') }

  if (!chosen || !organisationId) return <Navigate to="/" replace />
  if (context.error instanceof ApiError && context.error.code === 'SESSION_EXPIREE') {
    return <Navigate to="/connexion" replace />
  }
  if (context.isPending) return <AppShell me={me} home={home}><div className="px-8"><Loading /></div></AppShell>
  if (!context.data) {
    const needsMfa = context.error instanceof ApiError && context.error.code === 'MFA_REQUISE'
    return (
      <AppShell me={me} home={home}>
        <Page title={chosen.organisation_name}>
          {needsMfa ? (
            <section className="space-y-3 border-amber-300 bg-amber-50">
              <p role="alert">{t('home.mfaRequired')}</p>
              <LinkButton to="/profil" variant="primary">{t('profile.title')}</LinkButton>
            </section>
          ) : (
            <>
              <ErrorMessage error={context.error} />
              <Button onClick={() => void context.refetch()}>{t('common.retry')}</Button>
            </>
          )}
        </Page>
      </AppShell>
    )
  }
  const data = context.data
  // Avant les écrans : leurs textes en dépendent dès le premier affichage.
  setDateFormat(data.date_format)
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
      <AppShell
        me={me}
        groups={data.menus}
        home={home}
        banner={data.support && (
          // Bandeau permanent pendant une intervention de l'équipe Nodinno (spécifications 4.4).
          <p role="status" className="bg-amber-200 px-6 py-2 text-center text-sm font-medium">
            {t('support.banner', {
              level: t(`support.level.${data.support.level}`),
              date: new Date(data.support.ends_at).toLocaleString(),
            })}
          </p>
        )}
        tools={
          <>
            {/* L'établissement actif reste visible en permanence (spécifications 11.5). */}
            {data.establishments.length > 0 && (
              <select
                aria-label={t('context.establishment')}
                title={t('context.establishment')}
                className="control min-w-0 max-w-64 truncate py-1.5 font-medium"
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
              </select>
            )}
            <NotificationsBell />
          </>
        }
      >
        {children}
      </AppShell>
    </Organisation>
  )
}

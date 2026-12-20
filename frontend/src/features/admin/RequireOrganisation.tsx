import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate } from 'react-router'
import { request } from '@/api/client'
import { ErrorMessage, Page } from '@/components/ui'
import { useChosen } from '@/features/account/store'
import type { Me } from '@/features/auth/api'
import { Organisation, type Context } from './api'

/** Fournit aux écrans d'administration l'organisation active et les droits. */
export function RequireOrganisation({ me, children }: { me: Me; children: ReactNode }) {
  const { t } = useTranslation()
  const organisationId = useChosen(me)?.organisation_id
  const context = useQuery({
    queryKey: ['org', organisationId, 'me/context'],
    queryFn: () => request<Context>('me/context', { organisationId }),
    enabled: !!organisationId,
  })

  if (!organisationId) return <Navigate to="/" replace />
  if (context.isPending) return <p role="status">{t('common.loading')}</p>
  if (!context.data) {
    return (
      <Page title={t('app.name')}>
        <ErrorMessage error={context.error} />
        <Link to="/profil" className="underline">
          {t('profile.title')}
        </Link>
      </Page>
    )
  }
  return (
    <Organisation
      value={{
        organisationId,
        membershipId: context.data.membership_id,
        can: (permission) => context.data.permissions.includes(permission),
      }}
    >
      {children}
    </Organisation>
  )
}

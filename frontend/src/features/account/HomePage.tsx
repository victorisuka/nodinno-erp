import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button, ErrorMessage, Page } from '@/components/ui'
import { RequireOrganisation } from '@/features/admin/RequireOrganisation'
import type { Me } from '@/features/auth/api'
import { Dashboard } from '@/features/dashboard/Dashboard'
import { useActiveOrganisation, useChosen } from './store'
import { useLogout } from './useLogout'

/** E10 : accueil, avec E06 (choix de l'organisation) s'il y a plusieurs adhésions. */
export function HomePage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const { choose } = useActiveOrganisation()
  const active = useChosen(me)
  const logout = useLogout()

  if (active) {
    return (
      <RequireOrganisation me={me}>
        <Dashboard me={me} organisationName={active.organisation_name} />
      </RequireOrganisation>
    )
  }
  return (
    <Page title={t('home.chooseOrganisation')}>
      <p className="text-neutral-600">{t('home.signedIn', { name: `${me.first_name} ${me.last_name}` })}</p>
      {me.organisations.length === 0 && <p>{t('home.noOrganisation')}</p>}
      {me.organisations.length > 0 && (
        <ul className="space-y-2">
          {me.organisations.map((organisation) => (
            <li key={organisation.organisation_id}>
              <Button className="w-full justify-start py-3 text-base" onClick={() => choose(organisation.organisation_id)}>
                {organisation.organisation_name}
                {organisation.via_support && ` (${t('support.viaSupport')})`}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-neutral-200 pt-4 text-sm">
        {me.is_platform_staff && <Link to="/console" className="underline">{t('console.title')}</Link>}
        <Link to="/profil" className="underline">{t('profile.title')}</Link>
        <button type="button" className="underline" disabled={logout.isPending} onClick={() => logout.mutate()}>{t('home.logout')}</button>
      </div>
      <ErrorMessage error={logout.error} />
    </Page>
  )
}

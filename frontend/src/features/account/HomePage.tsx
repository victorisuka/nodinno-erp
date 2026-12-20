import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Button, ErrorMessage, Page } from '@/components/ui'
import { post, type Me } from '@/features/auth/api'
import { useActiveOrganisation } from './store'

/** Accueil provisoire, avec E06 (choix de l'organisation) s'il y a plusieurs adhésions. */
export function HomePage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { organisationId, choose } = useActiveOrganisation()
  const active =
    me.organisations.length === 1
      ? me.organisations[0]
      : me.organisations.find((o) => o.organisation_id === organisationId)

  const logout = useMutation({
    mutationFn: () => post('auth/logout'),
    onSuccess: () => {
      choose(null)
      queryClient.clear()
      navigate('/connexion')
    },
  })

  return (
    <Page title={active ? active.organisation_name : t('home.chooseOrganisation')}>
      {me.organisations.length === 0 && <p>{t('home.noOrganisation')}</p>}
      {!active && me.organisations.length > 1 && (
        <ul className="space-y-2">
          {me.organisations.map((organisation) => (
            <li key={organisation.organisation_id}>
              <Button onClick={() => choose(organisation.organisation_id)}>
                {organisation.organisation_name}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <p>{t('home.signedIn', { name: `${me.first_name} ${me.last_name}` })}</p>
      {active && me.organisations.length > 1 && (
        <button type="button" className="block underline" onClick={() => choose(null)}>
          {t('home.switchOrganisation')}
        </button>
      )}
      <Link to="/profil" className="block underline">
        {t('profile.title')}
      </Link>
      <Button onClick={() => logout.mutate()} disabled={logout.isPending}>
        {t('home.logout')}
      </Button>
      <ErrorMessage error={logout.error} />
    </Page>
  )
}

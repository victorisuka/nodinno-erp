import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Button, ErrorMessage, Page } from '@/components/ui'
import { useOrganisation, useOrgQuery, type Setup } from '@/features/admin/api'
import { RequireOrganisation } from '@/features/admin/RequireOrganisation'
import { NotificationsLink } from '@/features/settings/NotificationsPage'
import { post, type Me } from '@/features/auth/api'
import { useActiveOrganisation, useChosen } from './store'

/** E10 : accueil, avec E06 (choix de l'organisation) s'il y a plusieurs adhésions. */
export function HomePage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { choose } = useActiveOrganisation()
  const active = useChosen(me)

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
                {organisation.via_support && ` (${t('support.viaSupport')})`}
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
      {active && (
        <RequireOrganisation me={me} embedded>
          <SetupSteps />
          <NotificationsLink />
          <Menus />
        </RequireOrganisation>
      )}
      {me.is_platform_staff && (
        <Link to="/console" className="block underline">
          {t('console.title')}
        </Link>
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

/** Menu déjà filtré par le serveur selon l'établissement, les modules et les droits. */
function Menus() {
  const { t } = useTranslation()
  const { menus } = useOrganisation()
  return (
    <nav className="space-y-4">
      {menus.map((group) => (
        <section key={group.module}>
          <h2 className="font-medium">{t(`modules.${group.module}`)}</h2>
          <ul>
            {group.items.map((item) => (
              <li key={item.route}>
                <Link to={item.route} className="underline">
                  {t(item.label)}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </nav>
  )
}

/** Étapes de démarrage restantes (RG-ORG-02), pour qui voit l'organisation. */
function SetupSteps() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const setup = useOrgQuery<Setup>('organisation/setup-status', can('organisation.view'))
  const left = setup.data?.steps.filter((step) => !step.done) ?? []
  if (left.length === 0) return null
  return (
    <section role="status" className="space-y-1">
      <h2 className="font-medium">{t('setup.title')}</h2>
      <ul className="list-disc pl-5">
        {left.map((step) => (
          <li key={step.code}>{t(`setup.${step.code}`)}</li>
        ))}
      </ul>
    </section>
  )
}

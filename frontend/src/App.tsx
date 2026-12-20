import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, Route, Routes } from 'react-router'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Page } from '@/components/ui'
import { ChangePasswordForm } from '@/features/account/ChangePasswordForm'
import { HomePage } from '@/features/account/HomePage'
import { ProfilePage } from '@/features/account/ProfilePage'
import { useMe, type Me } from '@/features/auth/api'
import { InvitationPage } from '@/features/auth/InvitationPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { ForgotPasswordPage, ResetPasswordPage } from '@/features/auth/PasswordPages'

/** Réserve une page à une personne connectée dont le mot de passe n'est plus provisoire. */
function Private({ render }: { render: (me: Me) => ReactNode }) {
  const { t } = useTranslation()
  const me = useMe()
  if (me.isPending) return <p role="status">{t('common.loading')}</p>
  if (me.error instanceof ApiError && me.error.status === 403) {
    return <Navigate to="/connexion" replace />
  }
  if (!me.data) {
    return (
      <Page title={t('app.name')}>
        <ErrorMessage error={me.error} />
        <Button onClick={() => void me.refetch()}>{t('common.retry')}</Button>
      </Page>
    )
  }
  if (me.data.must_change_password) {
    // E05 : changement imposé à la première connexion d'un compte local.
    return (
      <Page title={t('forced.title')}>
        <p>{t('forced.intro')}</p>
        <ChangePasswordForm />
      </Page>
    )
  }
  return render(me.data)
}

export default function App() {
  return (
    <Routes>
      <Route path="/connexion" element={<LoginPage />} />
      <Route path="/mot-de-passe-oublie" element={<ForgotPasswordPage />} />
      <Route path="/reinitialisation/:token" element={<ResetPasswordPage />} />
      <Route path="/invitation/:token" element={<InvitationPage />} />
      <Route path="/" element={<Private render={(me) => <HomePage me={me} />} />} />
      <Route path="/profil" element={<Private render={(me) => <ProfilePage me={me} />} />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

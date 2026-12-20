import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Field, Form, Page } from '@/components/ui'
import { post } from './api'

function BackToLogin() {
  const { t } = useTranslation()
  return (
    <Link to="/connexion" className="underline">
      {t('common.backToLogin')}
    </Link>
  )
}

/** E03 : demande d'un lien. */
export function ForgotPasswordPage() {
  const { t } = useTranslation()
  const submit = useMutation({
    mutationFn: (values: Record<string, string>) => post('auth/password/forgot', values),
  })
  return (
    <Page title={t('forgot.title')}>
      {submit.isSuccess ? (
        <p role="status">{t('forgot.sent')}</p>
      ) : (
        <Form
          onSubmit={submit.mutate}
          pending={submit.isPending}
          error={submit.error}
          submit={t('forgot.submit')}
        >
          <Field name="email" type="email" label={t('login.email')} required />
        </Form>
      )}
      <BackToLogin />
    </Page>
  )
}

/** E03 : nouveau mot de passe depuis le lien reçu. */
export function ResetPasswordPage() {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const submit = useMutation({
    mutationFn: (values: Record<string, string>) =>
      post('auth/password/reset', { ...values, token }),
  })
  return (
    <Page title={t('reset.title')}>
      {submit.isSuccess ? (
        <p role="status">{t('reset.done')}</p>
      ) : (
        <Form
          onSubmit={submit.mutate}
          pending={submit.isPending}
          error={submit.error}
          submit={t('reset.submit')}
        >
          <Field
            name="password"
            type="password"
            label={t('common.newPassword')}
            autoComplete="new-password"
            minLength={12}
            required
          />
        </Form>
      )}
      <BackToLogin />
    </Page>
  )
}

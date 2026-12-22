import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Field, Form, Page } from '@/components/ui'
import { post, type LoginResult } from './api'

/** E01 (connexion) et E02 (double authentification). */
export function LoginPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [local, setLocal] = useState(false)
  const [needsCode, setNeedsCode] = useState(false)

  const submit = useMutation({
    mutationFn: ({ path, values }: { path: string; values: Record<string, string> }) =>
      post<LoginResult>(path, values),
    onSuccess: ({ status }) => {
      if (status === 'mfa_required') return setNeedsCode(true)
      // Rien ne doit rester en cache d'une session précédente.
      queryClient.clear()
      navigate('/')
    },
  })

  if (needsCode) {
    return (
      <Page title={t('mfa.title')} brand>
        <Form
          key="code"
          onSubmit={(values) => submit.mutate({ path: 'auth/mfa/verify', values })}
          pending={submit.isPending}
          error={submit.error}
          submit={t('login.submit')}
        >
          <Field name="code" label={t('mfa.codeOrRecovery')} autoComplete="one-time-code" required />
        </Form>
      </Page>
    )
  }

  return (
    <Page title={t('login.title')} brand>
      <Form
        key={local ? 'local' : 'email'}
        onSubmit={(values) => submit.mutate({ path: 'auth/login', values })}
        pending={submit.isPending}
        error={submit.error}
        submit={t('login.submit')}
      >
        {local ? (
          <>
            <Field name="organisation_code" label={t('login.organisationCode')} required />
            <Field name="username" label={t('login.username')} autoComplete="username" required />
          </>
        ) : (
          <Field
            name="email"
            type="email"
            label={t('login.email')}
            autoComplete="username"
            required
          />
        )}
        <Field
          name="password"
          type="password"
          label={t('login.password')}
          autoComplete="current-password"
          required
        />
      </Form>
      <button
        type="button"
        className="block underline"
        onClick={() => {
          submit.reset()
          setLocal(!local)
        }}
      >
        {t(local ? 'login.useEmail' : 'login.useLocal')}
      </button>
      <Link to="/mot-de-passe-oublie" className="block underline">
        {t('login.forgot')}
      </Link>
    </Page>
  )
}

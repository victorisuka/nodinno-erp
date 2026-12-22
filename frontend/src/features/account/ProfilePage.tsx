import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import { Field, Form, Page } from '@/components/ui'
import type { Me } from '@/features/auth/api'
import { AppShell } from '@/features/shell/AppShell'
import { ChangePasswordForm } from './ChangePasswordForm'
import { MfaSection } from './MfaSection'
import { SessionsSection } from './SessionsSection'

/** E07 : mon profil. */
export function ProfilePage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (values: Record<string, string>) =>
      request<Me>('me', { method: 'PATCH', body: values }),
    onSuccess: (data) => queryClient.setQueryData(['me'], data),
  })
  return (
    <AppShell me={me} home={{ to: '/', label: t('shell.home') }}>
    <Page title={t('profile.title')} back="/">
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t('profile.identity')}</h2>
        {save.isSuccess && <p role="status">{t('profile.saved')}</p>}
        <Form
          onSubmit={save.mutate}
          pending={save.isPending}
          error={save.error}
          submit={t('profile.save')}
        >
          <Field
            name="first_name"
            label={t('profile.firstName')}
            defaultValue={me.first_name}
            required
          />
          <Field
            name="last_name"
            label={t('profile.lastName')}
            defaultValue={me.last_name}
            required
          />
        </Form>
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t('profile.password')}</h2>
        <ChangePasswordForm />
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t('mfa.title')}</h2>
        <MfaSection enabled={me.mfa_enabled} />
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t('sessions.title')}</h2>
        <SessionsSection />
      </section>
    </Page>
    </AppShell>
  )
}

import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { request } from '@/api/client'
import { ErrorMessage, Field, Form, Page } from '@/components/ui'
import { post, type Invitation } from './api'

/** E04 : acceptation d'invitation. */
export function InvitationPage() {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const path = `auth/invitations/${encodeURIComponent(token)}`
  const invitation = useQuery({
    queryKey: ['invitation', token],
    queryFn: () => request<Invitation>(path),
    retry: false,
  })
  const accept = useMutation({
    mutationFn: (values: Record<string, string>) => post(path, values),
  })

  if (accept.isSuccess) {
    return (
      <Page title={t('invitation.title')}>
        <p role="status">{t('invitation.done')}</p>
        <Link to="/connexion" className="underline">
          {t('login.title')}
        </Link>
      </Page>
    )
  }

  return (
    <Page title={t('invitation.title')}>
      {invitation.isPending && <p role="status">{t('common.loading')}</p>}
      <ErrorMessage error={invitation.error} />
      {invitation.data && (
        <>
          <p>
            {t('invitation.intro', {
              organisation: invitation.data.organisation,
              email: invitation.data.email,
            })}
          </p>
          <Form
            onSubmit={accept.mutate}
            pending={accept.isPending}
            error={accept.error}
            submit={t('invitation.submit')}
          >
            {invitation.data.needs_password && (
              <>
                <Field
                  name="first_name"
                  label={t('profile.firstName')}
                  defaultValue={invitation.data.first_name}
                  required
                />
                <Field
                  name="last_name"
                  label={t('profile.lastName')}
                  defaultValue={invitation.data.last_name}
                  required
                />
                <Field
                  name="password"
                  type="password"
                  label={t('common.newPassword')}
                  autoComplete="new-password"
                  minLength={12}
                  required
                />
              </>
            )}
          </Form>
        </>
      )}
    </Page>
  )
}

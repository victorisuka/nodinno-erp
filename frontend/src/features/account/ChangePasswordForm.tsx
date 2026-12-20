import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Field, Form } from '@/components/ui'
import { post } from '@/features/auth/api'

export function ChangePasswordForm() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const submit = useMutation({
    mutationFn: (values: Record<string, string>) => post('auth/password/change', values),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['me'] }),
  })
  return (
    <>
      {submit.isSuccess && <p role="status">{t('profile.passwordChanged')}</p>}
      <Form
        onSubmit={submit.mutate}
        pending={submit.isPending}
        error={submit.error}
        submit={t('profile.changePassword')}
      >
        <Field
          name="current_password"
          type="password"
          label={t('profile.currentPassword')}
          autoComplete="current-password"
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
      </Form>
    </>
  )
}

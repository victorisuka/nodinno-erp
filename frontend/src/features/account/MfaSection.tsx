import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import { Button, Field, Form } from '@/components/ui'
import { post, type MfaSetup } from '@/features/auth/api'
import { QrCode } from './QrCode'

export function MfaSection({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['me'] })
  const send = (values: Record<string, string>) => post<MfaSetup>('me/mfa', values)
  const start = useMutation({ mutationFn: send })
  const confirm = useMutation({ mutationFn: send })
  const disable = useMutation({
    mutationFn: (values: Record<string, string>) =>
      request<void>('me/mfa', { method: 'DELETE', body: values }),
    onSuccess: () => {
      start.reset()
      confirm.reset()
      return refresh()
    },
  })
  const password = (
    <Field
      name="password"
      type="password"
      label={t('login.password')}
      autoComplete="current-password"
      required
    />
  )

  if (confirm.data?.recovery_codes) {
    return (
      <div className="space-y-3">
        <p role="status">{t('mfa.recovery')}</p>
        <ul className="grid grid-cols-2 gap-1 font-mono">
          {confirm.data.recovery_codes.map((code) => (
            <li key={code}>{code}</li>
          ))}
        </ul>
        <Button
          onClick={() => {
            confirm.reset()
            start.reset()
            void refresh()
          }}
        >
          {t('mfa.saved')}
        </Button>
      </div>
    )
  }
  if (enabled) {
    return (
      <>
        <p>{t('mfa.enabled')}</p>
        <Form
          onSubmit={disable.mutate}
          pending={disable.isPending}
          error={disable.error}
          submit={t('mfa.disable')}
        >
          {password}
        </Form>
      </>
    )
  }
  if (start.data?.secret) {
    return (
      <>
        <p>{t('mfa.scan')}</p>
        {start.data.uri && <QrCode value={start.data.uri} label={t('mfa.qrLabel')} />}
        <details>
          <summary className="cursor-pointer text-sm underline">{t('mfa.cannotScan')}</summary>
          <p className="mt-1 text-sm">{t('mfa.addSecret')}</p>
          <p className="font-mono break-all">{start.data.secret}</p>
          <a href={start.data.uri} className="underline">
            {t('mfa.openApp')}
          </a>
        </details>
        <Form
          key="confirm"
          onSubmit={confirm.mutate}
          pending={confirm.isPending}
          error={confirm.error}
          submit={t('mfa.confirm')}
        >
          <Field name="code" label={t('mfa.code')} autoComplete="one-time-code" required />
        </Form>
      </>
    )
  }
  return (
    <Form
      key="start"
      onSubmit={start.mutate}
      pending={start.isPending}
      error={start.error}
      submit={t('mfa.enable')}
    >
      {password}
    </Form>
  )
}

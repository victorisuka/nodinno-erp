import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { fetchHealth } from './api'

export function HealthStatus() {
  const { t } = useTranslation()
  const { isPending, isError, refetch } = useQuery({ queryKey: ['health'], queryFn: fetchHealth })

  if (isPending) return <p role="status">{t('health.loading')}</p>
  if (isError) {
    return (
      <p role="alert" className="text-red-700">
        {t('health.error')}{' '}
        <button type="button" className="underline" onClick={() => void refetch()}>
          {t('health.retry')}
        </button>
      </p>
    )
  }
  return (
    <p role="status" className="text-green-700">
      {t('health.ok')}
    </p>
  )
}

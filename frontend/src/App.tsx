import { useTranslation } from 'react-i18next'
import { HealthStatus } from '@/features/health/HealthStatus'

export default function App() {
  const { t } = useTranslation()
  return (
    <main className="mx-auto max-w-xl p-8">
      <h1 className="mb-4 text-2xl font-semibold">{t('app.name')}</h1>
      <HealthStatus />
    </main>
  )
}

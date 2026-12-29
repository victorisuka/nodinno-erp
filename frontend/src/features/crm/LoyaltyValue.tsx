import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { ReportBlock } from '@/components/ReportBlock'
import { ErrorMessage } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { count, figure } from './loyalty'
import { monthName } from './reports'

type Values = components['schemas']['LoyaltyValues']

/** Points promis aux membres, chaque mois : un chiffre pour l'expert-comptable, aucune écriture (8.5). */
export function LoyaltyValue() {
  const { t } = useTranslation()
  const { data, error } = useHereQuery<Values>('crm/loyalty/values')
  if (!data) return <ErrorMessage error={error} />
  const { now, months } = data
  const cells = (row: NonNullable<Values['now']>) => [count(row.points), count(row.accounts), `${figure(row.point_value)} ${row.currency}`, amount(row.value, row.currency)]
  return (
    <ReportBlock title={t('crmReports.value')} figures={4} strong={now ? [0] : []} empty={t('crmReports.noProgram')}
      heads={[t('crmReports.month'), t('crmReports.points'), t('crmReports.accounts'), t('crmReports.pointValue'), t('crmReports.worth')]}
      rows={[...(now ? [[t('crmReports.today'), ...cells(now)]] : []), ...months.map((row) => [monthName(row.month), ...cells(row)])]} />
  )
}

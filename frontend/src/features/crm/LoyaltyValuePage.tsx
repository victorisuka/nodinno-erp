import { useTranslation } from 'react-i18next'
import { LoyaltyValue } from './LoyaltyValue'
import { CrmPage } from './shared'

/** Points promis aux membres, pour l'expert-comptable (8.5). */
export function LoyaltyValuePage() {
  const { t } = useTranslation()
  return <CrmPage wide title={t('menu.crm.value')} subtitle={t('crmReports.valueNote')}><LoyaltyValue /></CrmPage>
}

import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'

/** Plafond de crédit dépassé : un responsable peut l'accepter, avec un motif (RG-AGE-05). */
export function OverLimit({ error, onAccept }: { error: unknown; onAccept: (reason: string) => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  if (!(error instanceof ApiError) || error.code !== 'PLAFOND_DEPASSE' || !canHere('credit.override')) return null
  return (
    <Button type="button" onClick={() => {
      const reason = window.prompt(t('credit.reason'))
      if (reason?.trim()) onAccept(reason)
    }}>
      {t('credit.accept')}
    </Button>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { openPdf } from '@/features/socle/billing'

/** Fiche à signer à l'arrivée (7.1) : produite à la demande, jamais conservée. */
export function RegistrationCardButton({ reservationId }: { reservationId: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const print = () => {
    setPending(true)
    setError(null)
    openPdf(`pms/reservations/${reservationId}/registration-card`, { organisationId, establishmentId }, {})
      .catch(setError)
      .finally(() => setPending(false))
  }
  return (
    <>
      <Button type="button" disabled={pending} onClick={print}>{t('stay.registrationCard')}</Button>
      <ErrorMessage error={error} />
    </>
  )
}

import type { TFunction } from 'i18next'
import { amount } from '@/features/socle/billing'

/** Ce qu'un circuit mesure : de l'argent, ou des destinataires quand il n'a pas de devise. */
export const size = (value: string | number | null, currency: string, t: TFunction) =>
  (currency || value === null ? amount(value, currency) : t('circuits.people', { count: Number(value), n: Number(value).toLocaleString('fr-FR') }))

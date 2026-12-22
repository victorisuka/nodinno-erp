import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { showDates } from '@/lib/dates'
import en from './en.json'
import fr from './fr.json'

/** Toute date glissée dans une phrase sort au format réglé pour l'organisation ou l'établissement. */
const dates = { type: 'postProcessor' as const, name: 'dates', process: showDates }

void i18n.use(dates).use(initReactI18next).init({
  postProcess: ['dates'],
  lng: 'fr',
  fallbackLng: 'fr',
  // L'anglais ne couvre que les pages ouvertes au client (décision 0037).
  resources: { fr: { translation: fr }, en: { translation: en } },
  interpolation: { escapeValue: false },
})

/** Les pages du client en anglais, sans changer la langue de l'interface. */
export const english = i18n.cloneInstance({ lng: 'en' })

export default i18n

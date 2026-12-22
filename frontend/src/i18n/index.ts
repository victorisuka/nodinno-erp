import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { showDates } from '@/lib/dates'
import fr from './fr.json'

/** Toute date glissée dans une phrase sort au format réglé pour l'organisation ou l'établissement. */
const dates = { type: 'postProcessor' as const, name: 'dates', process: showDates }

void i18n.use(dates).use(initReactI18next).init({
  postProcess: ['dates'],
  lng: 'fr',
  fallbackLng: 'fr',
  resources: { fr: { translation: fr } },
  interpolation: { escapeValue: false },
})

export default i18n

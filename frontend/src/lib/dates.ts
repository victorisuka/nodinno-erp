let format = 'DD/MM/YYYY'

/** Réglage « Format des dates » du contexte actif, rendu par `me/context`. */
export function setDateFormat(value: string | undefined) {
  format = value ?? 'DD/MM/YYYY'
}

/** Écrit les dates de l'API (AAAA-MM-JJ) dans le format réglé ; le reste du texte est inchangé. */
export const showDates = (text: string) =>
  text.replace(/\b(\d{4})-(\d{2})-(\d{2})\b(?!-)/g, (_, year: string, month: string, day: string) =>
    format.replace('YYYY', year).replace('MM', month).replace('DD', day))

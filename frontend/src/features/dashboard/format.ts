/** Dates de journée (AAAA-MM-JJ) lues en UTC : aucun décalage d'un jour selon le fuseau. */
const day = (iso: string, options: Intl.DateTimeFormatOptions) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString('fr-FR', { ...options, timeZone: 'UTC' })

export const shortDay = (iso: string) => day(iso, { day: 'numeric', month: 'short' })
export const longDay = (iso: string) => day(iso, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })

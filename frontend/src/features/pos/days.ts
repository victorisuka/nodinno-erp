/** Jours écrits « 2026-12-23 », sans fuseau : ceux du lieu, jamais ceux de l'appareil. */
const read = (day: string) => new Date(`${day}T00:00:00Z`)

export function addDays(day: string, count: number) {
  const date = read(day)
  date.setUTCDate(date.getUTCDate() + count)
  return date.toISOString().slice(0, 10)
}

/** Lundi de la semaine. */
export const monday = (day: string) => addDays(day, -((read(day).getUTCDay() + 6) % 7))

export const dayName = (day: string, options: Intl.DateTimeFormatOptions) =>
  read(day).toLocaleDateString('fr-FR', { ...options, timeZone: 'UTC' })

/** « 12:50 » et 15 minutes : « 13:05 » ; passé minuit, on repart de zéro. */
export function addMinutes(time: string, count: number) {
  const [hour, minute] = time.split(':').map(Number)
  const total = (hour * 60 + minute + count) % 1440
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

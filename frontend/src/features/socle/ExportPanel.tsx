import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { download } from './billing'

/** AAAA-MM-JJ à l'heure du poste ; toISOString donnerait la date de Greenwich. */
const iso = (date: Date) =>
  [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((n) => String(n).padStart(2, '0')).join('-')

/** Télécharge un classeur ; `path` porte déjà sa période. */
export function ExportButton({ path }: { path: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = () => {
    setPending(true)
    setError(null)
    download(path, { organisationId, establishmentId }).catch(setError).finally(() => setPending(false))
  }
  return (
    <>
      <Button disabled={pending} onClick={run}>{t(pending ? 'export.pending' : 'export.excel')}</Button>
      <ErrorMessage error={error} />
    </>
  )
}

/** Export d'un écran sur une période, du premier du mois à aujourd'hui par défaut (0040). */
export function ExportPanel({ path, info }: { path: string; info: string }) {
  const { t } = useTranslation()
  const [range, setRange] = useState(() => {
    const now = new Date()
    return { from: iso(new Date(now.getFullYear(), now.getMonth(), 1)), to: iso(now) }
  })
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('export.title')}</h2>
      <p className="text-sm">{info}</p>
      <div className="flex flex-wrap items-end gap-3">
        <Field type="date" label={t('export.from')} value={range.from} onChange={(e) => e.target.value && setRange({ ...range, from: e.target.value })} />
        <Field type="date" label={t('export.to')} value={range.to} onChange={(e) => e.target.value && setRange({ ...range, to: e.target.value })} />
        <ExportButton path={`${path}?${new URLSearchParams(range)}`} />
      </div>
    </section>
  )
}

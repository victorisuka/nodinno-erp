import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { upload } from '@/features/socle/billing'
import { IMPORT_TONES, type ImportRow } from './model'

const ORDER = ['erreur', 'different', 'a_modifier', 'a_creer', 'ignore', 'inchange']

/** Le plan officiel vient du comptable : simulé d'abord, écrit après son accord (4.1). */
export function ImportPanel() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [report, setReport] = useState<ImportRow[] | null>(null)
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const count = (status: string) => report?.filter((r) => r.status === status).length ?? 0
  const useful = count('a_creer') + count('a_modifier')
  async function send(chosen: File, confirm: boolean) {
    setBusy(true)
    setError(null)
    const form = new FormData()
    form.append('file', chosen)
    form.append('confirm', String(confirm))
    try {
      setReport(await upload<ImportRow[]>('accounting/accounts/import', { organisationId, establishmentId }, form))
      setDone(confirm)
      if (confirm) await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (failure) {
      if (!confirm) setReport(null)
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  // Ce qui demande une décision d'abord ; les lignes sans effet ne sont que comptées.
  const rows = report?.filter((r) => ['erreur', 'different', 'a_modifier', 'a_creer'].includes(r.status))
    .sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.line - b.line)
  return (
    <div className="space-y-4">
      <p className="text-sm text-neutral-600">{t('accounting.import.help')}</p>
      <p className="text-sm text-neutral-600">{t('accounting.import.columns')}</p>
      <Field type="file" accept=".csv,text/csv" label={t('accounting.import.file')} disabled={busy}
        onChange={(e) => {
          const chosen = e.target.files?.[0] ?? null
          setFile(chosen)
          setReport(null)
          setDone(false)
          if (chosen) void send(chosen, false)
        }} />
      <ErrorMessage error={error} />
      {report && rows && (
        <>
          <p role="status" className="flex flex-wrap gap-2">
            {done && <strong>{t('accounting.import.done')}</strong>}
            {ORDER.filter((s) => count(s) > 0).map((s) => <Badge key={s} tone={IMPORT_TONES[s]}>{t(`accounting.import.statuses.${s}`, { count: count(s) })}</Badge>)}
          </p>
          {!done && rows.length > 0 && (
            <ul className="max-h-80 divide-y overflow-auto text-sm">
              {rows.map((r) => (
                <li key={r.line} className="flex flex-wrap items-center gap-2 py-2">
                  <span className="text-neutral-600">{t('accounting.import.line', { line: r.line })}</span>
                  <strong className="tabular-nums">{r.number}</strong> {r.label}
                  {r.status !== 'a_creer' && <Badge tone={IMPORT_TONES[r.status]}>{t(`accounting.import.one.${r.status}`)}</Badge>}
                  {r.message}
                </li>
              ))}
            </ul>
          )}
          {!done && file && useful > 0 && <Button variant="primary" disabled={busy} onClick={() => void send(file, true)}>{t('accounting.import.confirm', { count: useful })}</Button>}
        </>
      )}
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { download } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { EXPORT_KINDS, useRange, type ExportPage, type ExportTemplates, type Situation } from './model'
import { LedgerFrame, RangeFields } from './shared'
import { Templates } from './TemplateEditor'

/** E172 : exports, dossier de révision et modèles de colonnes (Comptabilité, 13.5). */
export function ExportsPage() {
  const { t } = useTranslation()
  return (
    <LedgerFrame title={t('menu.accounting.exports')} help={t('accounting.exports.help')}>
      {(situation) => (situation.ledger!.status === 'actif' ? <Content situation={situation} /> : <p>{t('accounting.entry.inactive')}</p>)}
    </LedgerFrame>
  )
}

function Content({ situation }: { situation: Situation }) {
  const templates = useHereQuery<ExportTemplates>('accounting/export-templates')
  return (
    <>
      <ErrorMessage error={templates.error} />
      {templates.data && <Prepare situation={situation} templates={templates.data} />}
      <History />
      {templates.data && <Templates data={templates.data} />}
    </>
  )
}

function Prepare({ situation, templates }: { situation: Situation; templates: ExportTemplates }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const range = useRange(situation.today)
  const [kind, setKind] = useState('journal')
  const [format, setFormat] = useState('csv')
  const [chosen, setChosen] = useState('')
  const [note, setNote] = useState('')
  const [state, setState] = useState<{ pending: boolean; error: unknown }>({ pending: false, error: null })
  const entries = kind === 'ecritures'
  const review = kind === 'dossier-revision'
  const template = chosen || templates.rows[0]?.id
  async function run() {
    setState({ pending: true, error: null })
    const body = {
      kind, start: range.start, end: range.end, note, format: entries ? 'csv' : review ? 'zip' : format,
      ...(range.place && !review ? { establishment: range.place } : {}), ...(entries ? { template } : {}),
    }
    try {
      await download('accounting/exports/files', { organisationId, establishmentId }, body)
      setState({ pending: false, error: null })
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId, 'here', establishmentId] })
    } catch (error) {
      setState({ pending: false, error })
    }
  }
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.exports.prepare')}</CardTitle>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Select label={t('accounting.exports.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
          {EXPORT_KINDS.map((k) => <option key={k} value={k}>{t(`accounting.export.kinds.${k}`)}</option>)}
        </Select>
        <RangeFields range={range} situation={review ? { ...situation, places: [] } : situation} />
        {!entries && !review && (
          <Select label={t('accounting.exports.format')} value={format} onChange={(e) => setFormat(e.target.value)}>
            {(['csv', 'xlsx'] as const).map((f) => <option key={f} value={f}>{t(`accounting.exports.formats.${f}`)}</option>)}
          </Select>
        )}
        {entries && templates.rows.length > 0 && (
          <Select label={t('accounting.exports.template')} value={template} onChange={(e) => setChosen(e.target.value)}>
            {templates.rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </Select>
        )}
        <Field label={t('accounting.exports.note')} value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
      </div>
      {entries && <p className="text-sm">{t(templates.rows.length ? 'accounting.exports.entriesHelp' : 'accounting.exports.templateFirst')}</p>}
      {review && <p className="text-sm">{t('accounting.exports.reviewHelp')}</p>}
      <ErrorMessage error={state.error} />
      <Button variant="primary" disabled={state.pending || (entries && !template)} onClick={run}>{t(state.pending ? 'export.pending' : 'accounting.export.download')}</Button>
    </section>
  )
}

const size = (bytes: number) => (bytes < 1e6 ? `${Math.ceil(bytes / 1000).toLocaleString('fr-FR')} Ko` : `${(bytes / 1e6).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} Mo`)

/** Ce qui a déjà été remis, et ce qui a changé depuis. */
function History() {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const found = useHereQuery<ExportPage>(`accounting/exports/files?page=${page}`)
  const data = found.data
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.exports.history')}</CardTitle>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data?.results.length === 0 && <p className="text-sm">{t('accounting.exports.none')}</p>}
      <ul className="divide-y">
        {data?.results.map((r) => (
          <li key={r.id} className="space-y-1 py-3">
            <p className="flex flex-wrap items-center gap-2">
              <strong>{t(`accounting.export.kinds.${r.kind}`)}</strong>
              <span>{showDates(t('accounting.exports.period', { start: r.starts_on, end: r.ends_on }))}</span>
              <Badge>{r.format.toUpperCase()}</Badge>
              <Badge tone={r.later ? 'warning' : 'good'}>{t(r.later ? 'accounting.exports.later' : 'accounting.exports.same', { count: r.later })}</Badge>
            </p>
            <p className="text-sm text-neutral-600">{[showDates(t('accounting.exports.madeBy', { name: r.created_by, date: r.created_at.slice(0, 10) })), r.establishment, r.template, size(r.size), r.note].filter(Boolean).join(' · ')}</p>
            <p className="break-all text-xs text-neutral-600">{t('accounting.exports.hash', { hash: r.sha256 })}</p>
          </li>
        ))}
      </ul>
      {(page > 1 || data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </section>
  )
}

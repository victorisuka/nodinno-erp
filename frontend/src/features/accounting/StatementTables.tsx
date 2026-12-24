import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import type { StatementTable, StatementTables as Tables, TableImport } from './model'
import { DownloadButton } from './shared'

/** La table qui range les comptes dans les postes : préparée par l'un, publiée par l'autre (13.4). */
export function StatementTables() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const tables = useHereQuery<Tables>('accounting/statement-tables')
  const propose = useOrgMutation<Tables>(() => ({ path: 'accounting/statement-tables', here: true, body: {} }))
  if (tables.isPending) return <Loading />
  if (tables.error) return <ErrorMessage error={tables.error} />
  const { published, draft } = tables.data
  const edit = canHere('posting_rule.edit')
  return (
    <>
      <p className="text-sm text-neutral-600">{t('accounting.table.help')}</p>
      {!published && !draft && <p>{t('accounting.table.none')}</p>}
      {draft && <Draft table={draft} />}
      {edit && (
        <section className="space-y-3">
          <CardTitle>{t('accounting.table.prepare')}</CardTitle>
          <p className="text-sm text-neutral-600">{t('accounting.table.proposeHelp')}</p>
          <Button disabled={propose.isPending} onClick={() => { if (!draft || window.confirm(t('accounting.table.replaceConfirm'))) propose.mutate(undefined) }}>{t('accounting.table.propose')}</Button>
          <ErrorMessage error={propose.error} />
          <Import />
        </section>
      )}
      {published && (
        <section className="space-y-3">
          <CardTitle action={<Badge tone="good">{t('accounting.table.published')}</Badge>}>{t('accounting.table.numbered', { number: published.number })}</CardTitle>
          <p className="text-sm text-neutral-600">{showDates(t('accounting.table.publishedBy', { name: published.published_by, author: published.prepared_by, date: published.published_at!.slice(0, 10) }))}</p>
          <Content table={published} />
        </section>
      )}
    </>
  )
}

function Draft({ table }: { table: StatementTable }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const publish = useOrgMutation<Tables>(() => ({ path: `accounting/statement-tables/${table.id}/publish`, here: true, body: { version: table.version } }))
  const discard = useOrgMutation<Tables>(() => ({ path: `accounting/statement-tables/${table.id}?version=${table.version}`, method: 'DELETE', here: true }))
  const busy = publish.isPending || discard.isPending
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone="warning">{t('accounting.table.draft')}</Badge>}>{t('accounting.table.numbered', { number: table.number })}</CardTitle>
      <p className="text-sm">{t(`accounting.table.sources.${table.source}`, { name: table.prepared_by })}</p>
      {table.prepared_by_me && <p className="text-sm">{t('accounting.table.waitOther')}</p>}
      <Content table={table} />
      <ErrorMessage error={publish.error ?? discard.error} />
      <div className="flex flex-wrap gap-2">
        {canHere('posting_rule.publish') && !table.prepared_by_me && <Button variant="primary" disabled={busy} onClick={() => { if (window.confirm(t('accounting.table.publishConfirm'))) publish.mutate(undefined) }}>{t('accounting.table.publish')}</Button>}
        {canHere('posting_rule.edit') && <Button disabled={busy} onClick={() => { if (window.confirm(t('accounting.table.discardConfirm'))) discard.mutate(undefined) }}>{t('accounting.table.discard')}</Button>}
      </div>
    </section>
  )
}

function Content({ table }: { table: StatementTable }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <>
      {table.uncovered.length > 0 && <p className="text-sm"><Badge tone="warning">{t('accounting.table.uncovered')}</Badge> {table.uncovered.join(', ')}</p>}
      <div className="flex flex-wrap gap-2">
        <Button aria-expanded={open} onClick={() => setOpen(!open)}>{t(open ? 'accounting.table.hide' : 'accounting.table.show')}</Button>
        <DownloadButton path={`accounting/statement-tables/${table.id}/file`} label={t('accounting.table.download')} />
      </div>
      {open && (
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left">{['statement', 'item', 'accounts'].map((c) => <th key={c} className="py-2 pr-3">{t(`accounting.table.columns.${c}`)}</th>)}</tr></thead>
            <tbody>
              {table.items.map((i) => (
                <tr key={`${i.statement}-${i.code}`} className={`border-t align-top ${i.kind === 'poste' ? '' : 'font-semibold'}`}>
                  <td className="py-2 pr-3">{t(`accounting.table.statements.${i.statement}`)}</td>
                  <td className="min-w-48 py-2 pr-3">{i.code} {i.label}</td>
                  <td className="py-2 pr-3 tabular-nums">
                    {i.kind === 'poste' ? i.accounts.join(' ') : t('accounting.table.sum', { items: i.sum.join(' + ') })}
                    {i.depreciation.length > 0 && <span className="block text-neutral-600">{t('accounting.table.depreciation', { accounts: i.depreciation.join(' ') })}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

function Import() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [state, setState] = useState<{ busy?: boolean; error?: unknown; errors?: TableImport['errors'] }>({})
  async function send(file: File) {
    setState({ busy: true })
    const form = new FormData()
    form.append('file', file)
    try {
      const { errors } = await upload<TableImport>('accounting/statement-tables/import', { organisationId, establishmentId }, form)
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      setState({ errors })
    } catch (error) {
      setState({ error })
    }
  }
  return (
    <div className="space-y-3">
      <Field type="file" accept=".csv,text/csv" label={t('accounting.table.import')} disabled={state.busy} onChange={(e) => { const file = e.target.files?.[0]; if (file) void send(file) }} />
      <ErrorMessage error={state.error} />
      {state.errors?.length === 0 && <p role="status">{t('accounting.table.imported')}</p>}
      {!!state.errors?.length && (
        <div role="alert" className="text-sm">
          <p>{t('accounting.table.notImported')}</p>
          <ul className="list-disc pl-5">{state.errors.map((e, i) => <li key={i}>{e.line > 0 && `${t('accounting.import.line', { line: e.line })} : `}{e.message}</li>)}</ul>
        </div>
      )}
    </div>
  )
}

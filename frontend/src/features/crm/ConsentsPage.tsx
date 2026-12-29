import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { openPdf } from '@/features/socle/billing'
import { CHANNELS, DECISIONS, METHODS, PURPOSES, STATE_TONES, moment, type JournalRow, type Page, type SuppressionRow } from './model'
import { CrmPage, Pager } from './shared'

const VIEWS = ['journal', 'opposition'] as const

/** Journal des accords et liste d'opposition (E238). */
export function ConsentsPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const view = params.get('view') === 'opposition' ? 'opposition' : 'journal'
  return (
    <CrmPage title={t('menu.crm.consents')} subtitle={t('crm.journalHelp')}>
      <div role="tablist" className="tabs">
        {VIEWS.map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={view === name} onClick={() => setParams({ view: name }, { replace: true })}>{t(`crm.views.${name}`)}</button>)}
      </div>
      {view === 'journal' ? <Journal /> : <Opposition />}
    </CrmPage>
  )
}

function Journal() {
  const { t } = useTranslation()
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ page: String(page), ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) })
  const list = useHereQuery<Page<JournalRow>>(`crm/consents?${query}`)
  const set = (name: string, value: string) => { setFilters({ ...filters, [name]: value }); setPage(1) }
  const choice = (name: string, label: string, values: readonly string[], key: string) => (
    <Select label={label} value={filters[name] ?? ''} onChange={(e) => set(name, e.target.value)}>
      <option value="">{t('common.all')}</option>
      {values.map((v) => <option key={v} value={v}>{t(`${key}.${v}`)}</option>)}
    </Select>
  )
  return (
    <section className="space-y-4">
      <div className="form-grid">
        <Field label={t('crm.customer')} type="search" value={filters.q ?? ''} onChange={(e) => set('q', e.target.value)} />
        {choice('channel', t('crm.channel'), CHANNELS, 'preferences.channels')}
        {choice('purpose', t('crm.purpose'), PURPOSES, 'preferences.purposes')}
        {choice('decision', t('crm.decision'), DECISIONS, 'crm.states')}
        {choice('method', t('crm.method'), METHODS, 'crm.methods')}
      </div>
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('crm.noEvent')}</p>}
      <ul className="divide-y">{list.data?.results.map((row) => <JournalLine key={row.id} row={row} />)}</ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

function JournalLine({ row }: { row: JournalRow }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [error, setError] = useState<unknown>(null)
  const open = () => { setError(null); openPdf(`crm/consents/${row.id}/paper`, { organisationId, establishmentId }).catch(setError) }
  return (
    <li className="space-y-1 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={STATE_TONES[row.decision]}>{t(`crm.states.${row.decision}`)}</Badge>
        <Link className="font-medium underline" to={`/clients/${row.customer_id}`}>{row.customer_name}</Link>
        <span>{t(`preferences.purposes.${row.purpose}`)} · {t(`preferences.channels.${row.channel}`)} · {row.contact || t('crm.oldContact')}</span>
      </p>
      <p className="text-sm text-neutral-600">
        {[moment(row.occurred_at), t(`crm.methods.${row.method}`), row.establishment_name, row.collected_by, row.note].filter(Boolean).join(' · ')}
      </p>
      {row.text_body && (
        <details className="text-sm">
          <summary className="cursor-pointer underline">{t('crm.textShown', { version: row.text_version, language: t(`languages.${row.text_language}`) })}</summary>
          <p className="whitespace-pre-line pt-1">{row.text_body}</p>
        </details>
      )}
      {row.has_paper && <Button onClick={open}>{t('crm.openPaper')}</Button>}
      <ErrorMessage error={error} />
    </li>
  )
}

function Opposition() {
  const { t } = useTranslation()
  const [typed, setTyped] = useState('')
  const [contact, setContact] = useState('')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<SuppressionRow>>(`crm/suppressions?${new URLSearchParams({ page: String(page), ...(contact ? { contact } : {}) })}`)
  return (
    <section className="space-y-4">
      <p className="text-sm text-neutral-600">{t('crm.oppositionHelp')}</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setContact(typed.trim()); setPage(1) }}>
        <Field label={t('crm.exactContact')} type="search" value={typed} maxLength={254} onChange={(e) => setTyped(e.target.value)} />
        <Button type="submit">{t('crm.check')}</Button>
      </form>
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p role="status">{t(contact ? 'crm.notOpposed' : 'crm.noOpposition')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <p><strong>{row.contact || t('crm.hiddenContact')}</strong> · {t(`preferences.channels.${row.channel}`)} · {t(`preferences.purposes.${row.purpose}`)}</p>
            <p className="text-sm text-neutral-600">{moment(row.created_at)} · {t(`crm.methods.${row.reason}`)}</p>
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

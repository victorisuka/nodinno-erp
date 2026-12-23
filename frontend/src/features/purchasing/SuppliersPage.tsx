import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { STATUS_TONES, choices, useSetup, type ImportRow, type Supplier, type SupplierPage } from './model'

type Candidate = components['schemas']['Candidate']

/** E131 : fournisseurs de l'établissement, création rapide et import (Achats, 3.1). */
export function SuppliersPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [q, setQ] = useState('')
  const [everywhere, setEverywhere] = useState(false)
  const [archived, setArchived] = useState(false)
  const [page, setPage] = useState(1)
  const [panel, setPanel] = useState<'create' | 'import' | null>(null)
  const query = new URLSearchParams({ q, page: String(page), ...(everywhere ? { everywhere: '1' } : {}), ...(archived ? { archived: '1' } : {}) })
  const list = useHereQuery<SupplierPage>(`purchasing/suppliers?${query}`)
  const title = t('menu.purchasing.suppliers')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const close = <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
  return (
    <AdminPage title={title} loading={list.isPending} error={list.error}
      actions={canHere('supplier.create') && !panel && (
        <>
          <Button onClick={() => setPanel('import')}>{t('purchasing.import.open')}</Button>
          <Button variant="primary" onClick={() => setPanel('create')}>{t('purchasing.newSupplier')}</Button>
        </>
      )}>
      {panel === 'create' && <section><CardTitle action={close}>{t('purchasing.newSupplier')}</CardTitle><CreateForm /></section>}
      {panel === 'import' && <section><CardTitle action={close}>{t('purchasing.import.title')}</CardTitle><ImportPanel /></section>}
      <Field type="search" label={t('purchasing.search')} placeholder={t('purchasing.searchHint')} value={q}
        onChange={(e) => { setQ(e.target.value); setPage(1) }} />
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        <label className="flex gap-2"><input type="checkbox" checked={everywhere} onChange={(e) => { setEverywhere(e.target.checked); setPage(1) }} /> {t('purchasing.everywhere')}</label>
        <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => { setArchived(e.target.checked); setPage(1) }} /> {t('purchasing.showArchived')}</label>
      </div>
      {list.data?.results.length === 0 && <p>{t(q ? 'purchasing.noMatch' : 'purchasing.noSupplier')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-1">
            <p className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/fournisseurs/${row.id}`}>{row.name}</Link>
              <span className="text-sm text-neutral-600">{row.code}</span>
              {row.status !== 'actif' && <Badge tone={STATUS_TONES[row.status!]}>{t(`purchasing.statuses.${row.status}`)}</Badge>}
              {!row.open_here && <Badge>{t('purchasing.notHere')}</Badge>}
            </p>
            <p className="text-sm text-neutral-600">{[row.category, row.phone, row.email].filter(Boolean).join(' · ')}</p>
          </li>
        ))}
      </ul>
      {(page > 1 || list.data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

/** Un nom suffit ; une fiche proche est proposée avant de créer. */
function CreateForm() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const setup = useSetup()
  const [body, setBody] = useState<Record<string, unknown> | null>(null)
  const create = useOrgMutation<Supplier, Record<string, unknown>>(
    (values) => ({ path: 'purchasing/suppliers', body: values, here: true }),
    (made) => navigate(`/fournisseurs/${made.id}`),
  )
  const twins = create.error instanceof ApiError && create.error.code === 'DOUBLON_PROBABLE' ? (create.error.data.candidates as Candidate[]) : []
  function submit(v: Record<string, string>) {
    const values = {
      name: v.name, code: v.code, category_id: v.category_id || null,
      tax_identifiers: v.tax ? [{ type: 'NIF', value: v.tax }] : [],
      contacts: [{ name: v.contact, phone: v.phone, email: v.email }],
    }
    setBody(values)
    create.mutate(values)
  }
  return (
    <>
      {twins.length > 0 && (
        <div role="alert" className="mb-4 space-y-2 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{t('purchasing.duplicate')}</p>
          <ul>
            {twins.map((c) => (
              <li key={c.id}>
                <Link className="underline" to={`/fournisseurs/${c.id}`}>{c.name} ({c.number})</Link> · {c.reasons.map((r) => t(`purchasing.reasons.${r}`)).join(', ')}
              </li>
            ))}
          </ul>
          <Button disabled={create.isPending} onClick={() => create.mutate({ ...body, force: true })}>{t('purchasing.createAnyway')}</Button>
        </div>
      )}
      <Form onSubmit={submit} pending={create.isPending} error={twins.length ? null : create.error} submit={t('purchasing.create')}>
        <Field name="name" label={t('purchasing.name')} maxLength={120} required />
        <Field name="code" label={t('purchasing.code')} placeholder={t('purchasing.codeHint')} maxLength={20} />
        <Select name="category_id" label={t('purchasing.category')}>
          <option value="">{t('purchasing.noChoice')}</option>
          {choices(setup.data?.categories).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Select>
        <Field name="tax" label={t('purchasing.taxId')} maxLength={100} />
        <Field name="contact" label={t('purchasing.contactName')} maxLength={100} />
        <Field name="phone" type="tel" label={t('purchasing.phone')} maxLength={30} />
        <Field name="email" type="email" label={t('purchasing.email')} />
      </Form>
    </>
  )
}

/** Simulation d'abord : rien n'est créé avant l'accord (Achats, 3.1). */
function ImportPanel() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [report, setReport] = useState<ImportRow[] | null>(null)
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const count = report?.filter((r) => r.status === 'a_creer').length ?? 0
  async function send(chosen: File, confirm: boolean) {
    setBusy(true)
    setError(null)
    const form = new FormData()
    form.append('file', chosen)
    form.append('confirm', String(confirm))
    try {
      setReport(await upload<ImportRow[]>('purchasing/suppliers/import', { organisationId, establishmentId }, form))
      setDone(confirm)
      if (confirm) await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (failure) {
      setReport(null)
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-neutral-600">{t('purchasing.import.help')}</p>
      <Field type="file" accept=".csv,text/csv" label={t('purchasing.import.file')} disabled={busy}
        onChange={(e) => {
          const chosen = e.target.files?.[0] ?? null
          setFile(chosen)
          setReport(null)
          setDone(false)
          if (chosen) void send(chosen, false)
        }} />
      <ErrorMessage error={error} />
      {report && (
        <>
          <p role="status">{done ? t('purchasing.import.done', { count }) : t('purchasing.import.summary', { created: count, skipped: report.length - count })}</p>
          <ul className="max-h-80 divide-y overflow-auto text-sm">
            {report.map((r) => (
              <li key={r.line} className="flex flex-wrap items-center gap-2 py-2">
                <span className="text-neutral-600">{t('purchasing.import.line')} {r.line}</span>
                <strong>{r.name}</strong>
                {!(done && r.status === 'a_creer') && (
                  <Badge tone={r.status === 'erreur' ? 'critical' : r.status === 'doublon' ? 'warning' : 'good'}>{t(`purchasing.import.statuses.${r.status}`)}</Badge>
                )}
                {r.message}
              </li>
            ))}
          </ul>
          {!done && file && count > 0 && <Button variant="primary" disabled={busy} onClick={() => void send(file, true)}>{t('purchasing.import.confirm', { count })}</Button>}
        </>
      )}
    </div>
  )
}

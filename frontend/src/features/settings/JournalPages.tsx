import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type AuditPage = { count: number; next: string | null; results: components['schemas']['Audit'][] }
type SupportRow = components['schemas']['SupportAccess']
type Organisation = components['schemas']['Organisation']

/** E27 : journal d'audit, filtres, détail avant / après, export. */
export function JournalPage() {
  const { t } = useTranslation()
  const { can, organisationId } = useOrganisation()
  const [filters, setFilters] = useState({ action: '', from: '', to: '' })
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<string | null>(null)
  const [exportError, setExportError] = useState<unknown>(null)
  const query = new URLSearchParams({ ...filters, page: String(page) })
  const rows = useOrgQuery<AuditPage>(`audit-logs?${query}`)

  async function download() {
    setExportError(null)
    const csrf = /(?:^|; )csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ''
    const response = await fetch(`/api/v1/audit-logs/exports?${new URLSearchParams(filters)}`, {
      method: 'POST',
      headers: { 'X-Organisation-Id': organisationId, 'X-CSRFToken': csrf },
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      setExportError(new ApiError(response.status, body.code ?? 'ERREUR', body.message ?? ''))
      return
    }
    const link = document.createElement('a')
    link.href = URL.createObjectURL(await response.blob())
    link.download = 'audit.csv'
    link.click()
  }

  return (
    <AdminPage title={t('menu.audit')} loading={rows.isPending} error={rows.error}>
      <div className="grid grid-cols-3 gap-2">
        <Field label={t('journal.action')} value={filters.action}
          onChange={(e) => { setFilters({ ...filters, action: e.target.value }); setPage(1) }} />
        <Field label={t('journal.from')} type="date" value={filters.from}
          onChange={(e) => { setFilters({ ...filters, from: e.target.value }); setPage(1) }} />
        <Field label={t('journal.to')} type="date" value={filters.to}
          onChange={(e) => { setFilters({ ...filters, to: e.target.value }); setPage(1) }} />
      </div>
      {can('audit.export') && <Button onClick={() => void download()}>{t('journal.export')}</Button>}
      <ErrorMessage error={exportError} />
      {rows.data?.results.length === 0 && <p>{t('journal.none')}</p>}
      <ul className="divide-y text-sm">
        {rows.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <button type="button" className="text-left" onClick={() => setOpen(open === row.id ? null : row.id)}>
              <code>{row.action}</code> · {row.actor || t('journal.system')} ·{' '}
              {new Date(row.created_at).toLocaleString()}
            </button>
            {open === row.id && (
              <div className="mt-1 grid grid-cols-2 gap-2">
                <pre className="overflow-x-auto bg-neutral-100 p-2">{t('journal.before')} {JSON.stringify(row.before, null, 1)}</pre>
                <pre className="overflow-x-auto bg-neutral-100 p-2">{t('journal.after')} {JSON.stringify(row.after, null, 1)}</pre>
              </div>
            )}
          </li>
        ))}
      </ul>
      {rows.data && (page > 1 || rows.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!rows.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

/** E28 : demandes d'accès de l'équipe Nodinno, accord, durée, retrait. */
export function SupportPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const rows = useOrgQuery<SupportRow[]>('support-access')
  const decide = useOrgMutation<SupportRow, { id: string; action: string }>(({ id, action }) => ({
    path: `support-access/${id}/${action}`,
  }))
  return (
    <AdminPage title={t('menu.support')} loading={rows.isPending} error={rows.error}>
      {rows.data?.length === 0 && <p>{t('support.none')}</p>}
      <ul className="divide-y">
        {rows.data?.map((row) => (
          <li key={row.id} className="space-y-1 py-2">
            <p>
              <strong>{t(`support.level.${row.level}`)}</strong> · {t('support.hours', { count: row.duration_hours })} ·{' '}
              {t(`support.status.${row.status}`)}
              {row.active && row.ends_at && ` · ${t('support.until', { date: new Date(row.ends_at).toLocaleString() })}`}
            </p>
            <p className="text-sm text-neutral-600">{row.reason}</p>
            <div className="flex gap-2">
              {row.status === 'demandee' && can('support_access.grant') && (
                <Button onClick={() => {
                  if (window.confirm(t('support.confirmGrant', { count: row.duration_hours })))
                    decide.mutate({ id: row.id, action: 'grant' })
                }}>{t('support.grant')}</Button>
              )}
              {(row.status === 'demandee' || row.active) && can('support_access.revoke') && (
                <Button className="bg-red-800" onClick={() => decide.mutate({ id: row.id, action: 'revoke' })}>
                  {t(row.active ? 'support.revoke' : 'support.refuse')}
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={decide.error} />
    </AdminPage>
  )
}

/** E14 : fiche organisation (identité, valeurs par défaut, contact). */
export function OrganisationPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const organisation = useOrgQuery<Organisation>('organisation')
  const save = useOrgMutation<Organisation, Record<string, string>>((values) => ({
    path: 'organisation',
    method: 'PATCH',
    body: values,
  }))
  const data = organisation.data
  return (
    <AdminPage title={t('menu.organisation')} loading={organisation.isPending} error={organisation.error}>
      {data && (
        <fieldset disabled={!can('organisation.edit')}>
          <p className="mb-2">{data.code} · {t(`organisationStatus.${data.status}`)} · {data.base_currency}</p>
          <Form key={data.name} onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
            <Field name="name" label={t('establishment.name')} defaultValue={data.name} required />
            <Field name="timezone" label={t('establishment.timezone')} defaultValue={data.timezone} required />
            <Select name="language" label={t('organisation.language')} defaultValue={data.language}>
              <option value="fr">Français</option>
              <option value="en">English</option>
            </Select>
          </Form>
          {save.isSuccess && <p role="status">{t('organisation.saved')}</p>}
        </fieldset>
      )}
    </AdminPage>
  )
}

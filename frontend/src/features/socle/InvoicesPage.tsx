import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, ErrorMessage, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from './billing'
import { ExportPanel } from './ExportPanel'
import { LinesEditor, type EditableLine } from './LinesEditor'

type Row = components['schemas']['InvoiceRow']
type Invoice = components['schemas']['Invoice']
type Continuity = components['schemas']['Continuity']
type CustomerRow = components['schemas']['CustomerRow']
type Page = { count: number; next: string | null; results: Row[] }

const TONES: Record<string, Tone> = { emise: 'info', partiellement_reglee: 'warning', soldee: 'good' }

/** E45 : liste des factures, filtres, retard, rapport de continuité. */
export function InvoicesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [status, setStatus] = useState('')
  const [kind, setKind] = useState('')
  const [overdue, setOverdue] = useState(false)
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [creating, setCreating] = useState(false)
  const query = new URLSearchParams({ status, kind, q, page: String(page), ...(overdue ? { overdue: '1' } : {}) })
  const list = useHereQuery<Page>(`socle/invoices?${query}`)
  const continuity = useHereQuery<Continuity[]>('socle/invoices/continuity')

  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.invoices')}>
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  return (
    <AdminPage title={t('menu.socle.invoices')} loading={list.isPending} error={list.error}
      actions={canHere('invoice.create') && (
        <Button variant={creating ? 'secondary' : 'primary'} onClick={() => setCreating(!creating)}>{t(creating ? 'common.cancel' : 'invoices.new')}</Button>
      )}>
      {creating && <NewInvoice />}
      <div className="grid grid-cols-2 gap-3">
        <Select label={t('customers.status')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          {['brouillon', 'emise', 'partiellement_reglee', 'soldee', 'annulee'].map((s) => (
            <option key={s} value={s}>{t(`invoices.statuses.${s}`)}</option>
          ))}
        </Select>
        <Field label={t('invoices.number')} value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
        <Select label={t('creditNotes.type')} value={kind} onChange={(e) => { setKind(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          <option value="facture">{t('invoices.kinds.facture')}</option>
          <option value="avoir">{t('invoices.kinds.avoir')}</option>
        </Select>
      </div>
      <label className="flex gap-2">
        <input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} /> {t('invoices.onlyOverdue')}
      </label>
      {list.data?.results.length === 0 && <p>{t('invoices.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <span className="float-right ml-3 space-x-1.5">
              {row.overdue && <Badge tone="critical">{t('invoices.overdue')}</Badge>}
              <Badge tone={TONES[row.status ?? '']}>{t(`invoices.statuses.${row.status}`)}</Badge>
            </span>
            <Link to={`/factures/${row.id}`} className="underline">
              {row.number || t('invoices.draft')}
            </Link>{' '}
            · {row.customer_name} · {amount(row.total, row.currency)}
            <span className="block text-sm text-neutral-600">
              {row.issue_date && t('invoices.issuedOn', { date: row.issue_date })}
            </span>
          </li>
        ))}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
      <ExportPanel path="socle/exports/invoices" info={t('export.invoices')} />
      {continuity.data && continuity.data.length > 0 && (
        <section className="text-sm">
          <h2 className="font-medium">{t('invoices.continuity')}</h2>
          {continuity.data.map((c) => (
            <p key={`${c.kind}-${c.period}`}>
              {t('invoices.series', { kind: t(`invoices.kinds.${c.kind}`), period: c.period, first: c.first, last: c.last })}{' '}
              {c.missing.length === 0 ? `· ${t('invoices.noGap')}` : <strong className="text-red-700">· {t('invoices.gaps', { list: c.missing.join(', ') })}</strong>}
            </p>
          ))}
        </section>
      )}
    </AdminPage>
  )
}

function NewInvoice() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [search, setSearch] = useState('')
  const [customer, setCustomer] = useState<CustomerRow | null>(null)
  const [lines, setLines] = useState<EditableLine[]>([{ label: '', quantity: '1', unit_price: '', family: '' }])
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`)
  const create = useOrgMutation<Invoice, void>(
    () => ({
      path: 'socle/invoices',
      body: { customer_id: customer?.id, lines: lines.filter((l) => l.label.trim()) },
      here: true,
    }),
    (invoice) => navigate(`/factures/${invoice.id}`),
  )
  return (
    <section className="space-y-3 rounded border border-neutral-300 p-3">
      {customer ? (
        <p>
          {t('invoices.customer')} : <strong>{customer.name}</strong> ({customer.number}){' '}
          <button type="button" className="underline" onClick={() => setCustomer(null)}>{t('invoices.change')}</button>
        </p>
      ) : (
        <>
          <Field label={t('invoices.findCustomer')} value={search} onChange={(e) => setSearch(e.target.value)} />
          <ul className="text-sm">
            {found.data?.results.slice(0, 8).map((c) => (
              <li key={c.id}>
                <button type="button" className="underline" onClick={() => setCustomer(c)}>
                  {c.name} ({c.number})
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      <LinesEditor lines={lines} onChange={setLines} />
      <ErrorMessage error={create.error} />
      <Button variant="primary" disabled={!customer || create.isPending} onClick={() => create.mutate()}>
        {t('invoices.createDraft')}
      </Button>
    </section>
  )
}

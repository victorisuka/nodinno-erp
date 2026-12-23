import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'
import { showDates } from '@/lib/dates'
import { INVOICE_STATUSES, INVOICE_TONES, type InvoicePage } from './model'

/** E142 : factures des fournisseurs, par état et par échéance (Achats, section 8). */
export function InvoicesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  // Les filtres restent dans l'adresse : on les retrouve au retour d'une fiche.
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const list = useHereQuery<InvoicePage>(`purchasing/invoices?${params}`)
  const title = t('menu.purchasing.invoices')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  const filtered = [...params.keys()].some((name) => name !== 'page')
  return (
    <AdminPage title={title} loading={list.isPending} error={list.error}
      actions={(
        <>
          {canHere('purchase_report.view') && <ExportButton path="purchasing/reports/export" />}
          {canHere('supplier_invoice.create') && <LinkButton variant="primary" to="/factures-fournisseurs/nouvelle">{t('purchasing.invoices.new')}</LinkButton>}
        </>
      )}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('purchasing.invoices.search')} value={params.get('q') ?? ''} onChange={(e) => filter('q', e.target.value)} />
        <Select label={t('purchasing.invoices.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('purchasing.invoices.allStatuses')}</option>
          {INVOICE_STATUSES.map((s) => <option key={s} value={s}>{t(`purchasing.invoices.statuses.${s}`)}</option>)}
        </Select>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {(['overdue', 'asked'] as const).map((name) => (
          <label key={name} className="flex gap-2"><input type="checkbox" checked={params.has(name)} onChange={(e) => filter(name, e.target.checked ? '1' : '')} /> {t(`purchasing.invoices.only.${name}`)}</label>
        ))}
      </div>
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.invoices.noMatch' : 'purchasing.invoices.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <p className="flex flex-wrap items-center gap-2">
                <Link className="font-semibold underline" to={`/factures-fournisseurs/${row.id}`}>{row.supplier_number}</Link>
                <Badge tone={INVOICE_TONES[row.status]}>{t(`purchasing.invoices.statuses.${row.status}`)}</Badge>
                {row.overdue && <Badge tone="critical">{t('purchasing.invoices.overdue')}</Badge>}
                {row.status === 'en_ecart' && row.asked && <Badge tone="info">{t('purchasing.invoices.asked')}</Badge>}
                {row.status === 'saisie' && !row.matched && <Badge>{t('purchasing.invoices.toMatch')}</Badge>}
              </p>
              <p className="text-sm text-neutral-600">{[row.supplier_name, t('purchasing.invoices.dated', { date: showDates(row.invoiced_on) }), t('purchasing.invoices.dueBy', { date: showDates(row.due_on) })].join(' · ')}</p>
            </div>
            <p className="text-right tabular-nums">
              <strong>{amount(row.total, row.currency)}</strong>
              {row.payable !== row.total && <span className="block text-sm text-neutral-600">{t(row.status === 'payee' ? 'purchasing.invoices.paid' : 'purchasing.invoices.payable', { value: amount(row.payable, row.currency) })}</span>}
            </p>
          </li>
        ))}
      </ul>
      {(page > 1 || list.data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => filter('page', String(page - 1))}>{t('common.previous')}</Button>
          <Button disabled={!list.data?.next} onClick={() => filter('page', String(page + 1))}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

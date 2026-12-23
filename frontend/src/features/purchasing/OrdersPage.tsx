import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { OrderStatus } from './OrderSheet'
import { ORDER_STATUSES, PROGRESS_TONES, useOrderSetup, type Order, type OrderPage as Orders, type SupplierPage } from './model'

/** E137 : commandes de l'établissement (Achats, 5.2). */
export function OrdersPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  // Les filtres restent dans l'adresse : on les retrouve au retour d'une fiche.
  const [params, setParams] = useSearchParams()
  const [adding, setAdding] = useState(false)
  const q = params.get('q') ?? ''
  const page = Number(params.get('page') ?? 1)
  const list = useHereQuery<Orders>(`purchasing/orders?${params}`)
  const buyer = canHere('purchase_order.buy_direct')
  const direct = useOrderSetup(buyer).data?.direct_limit
  const title = t('menu.purchasing.orders')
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
      actions={!adding && (
        <>
          {buyer && !!direct && <LinkButton to="/commandes-achat/direct">{t('purchasing.direct.title')}</LinkButton>}
          {canHere('purchase_order.create') && <Button variant="primary" onClick={() => setAdding(true)}>{t('purchasing.orders.new')}</Button>}
        </>
      )}>
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>}>{t('purchasing.orders.new')}</CardTitle>
          <NewOrder />
        </section>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('purchasing.orders.search')} value={q} onChange={(e) => filter('q', e.target.value)} />
        <Select label={t('purchasing.orders.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('purchasing.orders.allStatuses')}</option>
          {ORDER_STATUSES.map((s) => <option key={s} value={s}>{t(`purchasing.orders.statuses.${s}`)}</option>)}
        </Select>
      </div>
      <label className="flex gap-2"><input type="checkbox" checked={params.has('late')} onChange={(e) => filter('late', e.target.checked ? '1' : '')} /> {t('purchasing.orders.onlyLate')}</label>
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.orders.noMatch' : 'purchasing.orders.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => {
          const due = row.promised_on ?? row.expected_on
          return (
            <li key={row.id} className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <Link className="font-semibold underline" to={`/commandes-achat/${row.id}`}>{row.number || t('purchasing.orders.draftOf', { date: row.created_at.slice(0, 10) })}</Link>
                  <OrderStatus order={row} />
                  {row.direct && <Badge>{t('purchasing.direct.title')}</Badge>}
                  {row.revising && <Badge tone="info">{t('purchasing.orders.revising')}</Badge>}
                  {row.received !== 'aucune' && <Badge tone={PROGRESS_TONES[row.received]}>{t(`purchasing.receipts.progress.${row.received}`)}</Badge>}
                  {row.late && <Badge tone="critical">{t('purchasing.orders.late')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {[row.supplier_name, due && t(row.promised_on ? 'purchasing.orders.promisedFor' : 'purchasing.orders.expectedFor', { date: showDates(due) })].filter(Boolean).join(' · ')}
                </p>
              </div>
              {row.total !== null && <strong className="tabular-nums">{amount(row.total, row.currency)}</strong>}
            </li>
          )
        })}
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

/** Le fournisseur suffit : sa fiche donne le contact, la devise, les conditions et le délai. */
function NewOrder() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const suppliers = useHereQuery<SupplierPage>(`purchasing/suppliers?${new URLSearchParams({ page_size: '100', page: '1', q })}`)
  const create = useOrgMutation<Order, Record<string, string>>((body) => ({ path: 'purchasing/orders', body, here: true }), (made) => navigate(`/commandes-achat/${made.id}`))
  const rows = suppliers.data?.results.filter((s) => s.status === 'actif') ?? []
  return (
    <>
      <ErrorMessage error={suppliers.error} />
      {(q || suppliers.data?.next) && <Field type="search" label={t('purchasing.search')} value={q} onChange={(e) => setQ(e.target.value)} />}
      {suppliers.data && !q && rows.length === 0
        ? <p>{t('purchasing.orders.noSupplier')} <Link className="underline" to="/fournisseurs">{t('menu.purchasing.suppliers')}</Link></p>
        : (
          <Form pending={create.isPending} error={create.error} submit={t('purchasing.orders.start')} onSubmit={create.mutate}>
            <Select name="supplier_id" label={t('purchasing.supplier')} defaultValue="" required>
              <option value="" disabled>{t('purchasing.choose')}</option>
              {rows.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </Select>
          </Form>
        )}
    </>
  )
}

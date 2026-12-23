import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { NOTE_TONES, RETURN_STATUSES, RETURN_TONES, creditPath, type CreditNotePage, type ExpectedCredit, type ReturnPage } from './model'

/** E144 : ce qui repart chez le fournisseur, et les avoirs qu'il doit (Achats, section 9). */
export function ReturnsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  // L'onglet et les filtres restent dans l'adresse : on les retrouve au retour d'une fiche.
  const [params, setParams] = useSearchParams()
  const title = t('menu.purchasing.returns')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const invoices = canHere('supplier_invoice.view')
  const tabs = [...(canHere('supplier_return.view') ? ['returns'] : []), ...(invoices ? ['expected', 'notes'] : [])]
  const tab = tabs.find((name) => name === params.get('tab')) ?? tabs[0]
  return (
    <AdminPage title={title}>
      {tabs.length > 1 && (
        <div role="tablist" className="tabs">
          {tabs.map((name) => <button key={name} type="button" role="tab" aria-selected={tab === name} className="tab" onClick={() => setParams({ tab: name }, { replace: true })}>{t(`purchasing.returns.tabs.${name}`)}</button>)}
        </div>
      )}
      {tab === 'returns' && <Returns />}
      {tab === 'expected' && <Expected />}
      {tab === 'notes' && <Notes />}
    </AdminPage>
  )
}

/** Les filtres de la liste montrée, sans l'onglet, qui n'intéresse pas le serveur. */
function useFilters() {
  const [params, setParams] = useSearchParams()
  const query = new URLSearchParams(params)
  query.delete('tab')
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  return { query, filter, page: Number(query.get('page') ?? 1), filtered: [...query.keys()].some((name) => name !== 'page') }
}

function Pages({ page, more, onPage }: { page: number; more: boolean; onPage: (page: string) => void }) {
  const { t } = useTranslation()
  if (page === 1 && !more) return null
  return (
    <div className="flex gap-2">
      <Button disabled={page === 1} onClick={() => onPage(String(page - 1))}>{t('common.previous')}</Button>
      <Button disabled={!more} onClick={() => onPage(String(page + 1))}>{t('common.next')}</Button>
    </div>
  )
}

function Row({ head, detail, value }: { head: ReactNode; detail: ReactNode; value?: ReactNode }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-3">
      <div className="space-y-1">
        <p className="flex flex-wrap items-center gap-2">{head}</p>
        <p className="text-sm text-neutral-600">{detail}</p>
      </div>
      {value}
    </li>
  )
}

function Returns() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const { query, filter, page, filtered } = useFilters()
  const list = useHereQuery<ReturnPage>(`purchasing/returns?${query}`)
  return (
    <>
      <p>{t('purchasing.returns.startHelp')} {canHere('goods_receipt.view') && canHere('supplier_return.create') && <Link className="underline" to="/receptions">{t('purchasing.returns.seeReceipts')}</Link>}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('purchasing.returns.search')} value={query.get('q') ?? ''} onChange={(e) => filter('q', e.target.value)} />
        <Select label={t('purchasing.returns.status')} value={query.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('purchasing.returns.allStatuses')}</option>
          {RETURN_STATUSES.map((s) => <option key={s} value={s}>{t(`purchasing.returns.statuses.${s}`)}</option>)}
        </Select>
      </div>
      <ErrorMessage error={list.error} />
      {list.isPending && <Loading />}
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.returns.noMatch' : 'purchasing.returns.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((r) => (
          <Row key={r.id}
            head={<><Link className="font-semibold underline" to={`/retours-fournisseurs/${r.id}`}>{r.number || t('purchasing.returns.draftOf', { number: r.receipt_number })}</Link><Badge tone={RETURN_TONES[r.status]}>{t(`purchasing.returns.statuses.${r.status}`)}</Badge></>}
            detail={[r.supplier_name, showDates(r.returned_on), t('purchasing.returns.fromReceipt', { number: r.receipt_number }), t(`purchasing.returns.outcomes.${r.outcome}`)].join(' · ')}
            value={r.value !== null && <strong className="tabular-nums">{amount(r.value, r.base_currency)}</strong>} />
        ))}
      </ul>
      <Pages page={page} more={!!list.data?.next} onPage={(value) => filter('page', value)} />
    </>
  )
}

/** Ce que les fournisseurs doivent encore, le plus ancien en premier. */
function Expected() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<ExpectedCredit[]>('purchasing/credit-notes/expected')
  const rows = list.data ?? []
  const totals = Object.entries(rows.reduce<Record<string, number>>((all, r) => ({ ...all, [r.currency]: (all[r.currency] ?? 0) + Number(r.left) }), {}))
  return (
    <>
      <ErrorMessage error={list.error} />
      {list.isPending && <Loading />}
      {list.data && <p>{rows.length === 0 ? t('purchasing.credits.noExpected') : <strong>{t('purchasing.credits.expectedTotal', { value: totals.map(([currency, value]) => amount(value, currency)).join(' + ') })}</strong>}</p>}
      <ul className="divide-y">
        {rows.map((r) => (
          <Row key={`${r.invoice_id}${r.kind}${r.return_id}`}
            head={<><strong>{r.supplier}</strong><Badge tone={r.days > 30 ? 'critical' : 'warning'}>{t('purchasing.credits.since', { count: r.days })}</Badge></>}
            detail={(
              <>
                {r.return_id && canHere('supplier_return.view') ? <Link className="underline" to={`/retours-fournisseurs/${r.return_id}`}>{t('purchasing.credits.forReturn', { number: r.return_number })}</Link> : r.return_id ? t('purchasing.credits.forReturn', { number: r.return_number }) : t('purchasing.credits.kinds.ecart')}
                {' · '}<Link className="underline" to={`/factures-fournisseurs/${r.invoice_id}`}>{t('purchasing.credits.onInvoice', { number: r.invoice_number })}</Link>
                {Number(r.received) > 0 && ` · ${t('purchasing.credits.alreadyReceived', { value: amount(r.received ?? '0', r.currency) })}`}
              </>
            )}
            value={(
              <div className="flex flex-wrap items-center gap-3">
                <strong className="tabular-nums">{amount(r.left ?? '0', r.currency)}</strong>
                {canHere('supplier_invoice.create') && <LinkButton to={creditPath(r)} aria-label={t('purchasing.credits.enterNamed', { number: r.invoice_number, supplier: r.supplier, reason: r.return_id ? t('purchasing.credits.forReturn', { number: r.return_number }) : t('purchasing.credits.kinds.ecart') })}>{t('purchasing.credits.enter')}</LinkButton>}
              </div>
            )} />
        ))}
      </ul>
    </>
  )
}

function Notes() {
  const { t } = useTranslation()
  const { query, filter, page, filtered } = useFilters()
  const list = useHereQuery<CreditNotePage>(`purchasing/credit-notes?${query}`)
  return (
    <>
      <p>{t('purchasing.credits.otherHelp')}</p>
      <Field type="search" label={t('purchasing.credits.search')} value={query.get('q') ?? ''} onChange={(e) => filter('q', e.target.value)} />
      <label className="flex gap-2"><input type="checkbox" checked={query.has('pending')} onChange={(e) => filter('pending', e.target.checked ? '1' : '')} /> {t('purchasing.credits.onlyPending')}</label>
      <ErrorMessage error={list.error} />
      {list.isPending && <Loading />}
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.credits.noMatch' : 'purchasing.credits.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((n) => (
          <Row key={n.id}
            head={<><Link className="font-semibold underline" to={`/retours-fournisseurs/avoirs/${n.id}`}>{n.supplier_number}</Link><Badge tone={NOTE_TONES[n.status]}>{t(`purchasing.credits.statuses.${n.status}`)}</Badge></>}
            detail={[n.supplier_name, showDates(n.credited_on), t('purchasing.credits.onInvoice', { number: n.invoice_number }), n.return_number ? t('purchasing.credits.forReturn', { number: n.return_number }) : t(`purchasing.credits.kinds.${n.kind}`)].join(' · ')}
            value={<strong className="tabular-nums">{amount(n.total, n.currency)}</strong>} />
        ))}
      </ul>
      <Pages page={page} more={!!list.data?.next} onPage={(value) => filter('page', value)} />
    </>
  )
}

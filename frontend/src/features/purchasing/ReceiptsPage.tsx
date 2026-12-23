import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { PROGRESS_TONES, RECEIPT_STATUSES, RECEIPT_TONES, useReceive, type Deliveries, type ReceiptList } from './model'

/** E141 : livraisons attendues et réceptions de l'établissement (Achats, section 7). */
export function ReceiptsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  // Les filtres restent dans l'adresse : on les retrouve au retour d'une fiche.
  const [params, setParams] = useSearchParams()
  const title = t('menu.purchasing.receipts')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    if (name === 'q') next.delete('expected')
    setParams(next, { replace: true })
  }
  return (
    <AdminPage title={title}>
      <Field type="search" label={t('purchasing.receipts.search')} value={params.get('q') ?? ''} onChange={(e) => filter('q', e.target.value)} />
      <Expected q={params.get('q') ?? ''} page={Number(params.get('expected') ?? 1)} onPage={(n) => filter('expected', String(n))} />
      <Made params={params} filter={filter} />
    </AdminPage>
  )
}

function Expected({ q, page, onPage }: { q: string; page: number; onPage: (page: number) => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<Deliveries>(`purchasing/deliveries?${new URLSearchParams({ q, page: String(page) })}`)
  const receive = useReceive()
  const editable = canHere('goods_receipt.create')
  return (
    <section className="space-y-3">
      <CardTitle>{t('purchasing.receipts.expected')}</CardTitle>
      <ErrorMessage error={list.error ?? receive.error} />
      {list.data?.results.length === 0 && <p>{t(q ? 'purchasing.receipts.noExpectedMatch' : 'purchasing.receipts.noExpected')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.order_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="space-y-1">
              <p className="flex flex-wrap items-center gap-2">
                <strong>{row.supplier_name}</strong> {row.number}
                {row.received !== 'aucune' && <Badge tone={PROGRESS_TONES[row.received]}>{t(`purchasing.receipts.progress.${row.received}`)}</Badge>}
                {row.late && <Badge tone="critical">{t('purchasing.orders.late')}</Badge>}
              </p>
              {row.due_on && <p className="text-sm text-neutral-600">{t('purchasing.receipts.dueOn', { date: row.due_on })}</p>}
            </div>
            {row.checking_id
              ? <LinkButton to={`/receptions/${row.checking_id}`} aria-label={t('purchasing.receipts.resumeNamed', { number: row.number })}>{t(editable ? 'purchasing.receipts.resume' : 'purchasing.receipts.open')}</LinkButton>
              : editable && <Button variant="primary" disabled={receive.isPending} aria-label={t('purchasing.receipts.receiveNamed', { number: row.number })} onClick={() => receive.mutate(row.order_id)}>{t('purchasing.receipts.receive')}</Button>}
          </li>
        ))}
      </ul>
      <Pages page={page} more={!!list.data?.next} onPage={onPage} />
    </section>
  )
}

function Made({ params, filter }: { params: URLSearchParams; filter: (name: string, value: string) => void }) {
  const { t } = useTranslation()
  const asked = new URLSearchParams(params)
  asked.delete('expected')
  const list = useHereQuery<ReceiptList>(`purchasing/receipts?${asked}`)
  const page = Number(params.get('page') ?? 1)
  const filtered = params.has('q') || params.has('status') || params.has('excess')
  return (
    <section className="space-y-3">
      <CardTitle>{t('purchasing.receipts.made')}</CardTitle>
      <Select label={t('purchasing.receipts.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
        <option value="">{t('purchasing.orders.allStatuses')}</option>
        {RECEIPT_STATUSES.map((s) => <option key={s} value={s}>{t(`purchasing.receipts.statuses.${s}`)}</option>)}
      </Select>
      <label className="flex gap-2"><input type="checkbox" checked={params.has('excess')} onChange={(e) => filter('excess', e.target.checked ? '1' : '')} /> {t('purchasing.receipts.onlyExcess')}</label>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.receipts.noMatch' : 'purchasing.receipts.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="space-y-1">
              <p className="flex flex-wrap items-center gap-2">
                <Link className="font-semibold underline" to={`/receptions/${row.id}`}>{row.number || t('purchasing.receipts.checkOf', { number: row.order_number })}</Link>
                <Badge tone={RECEIPT_TONES[row.status]}>{t(`purchasing.receipts.statuses.${row.status}`)}</Badge>
                {row.status === 'en_controle' && row.excess_asked && <Badge tone="warning">{t('purchasing.receipts.excessWaiting')}</Badge>}
                {row.refused && <Badge tone="warning">{t('purchasing.receipts.hasRefused')}</Badge>}
              </p>
              <p className="text-sm text-neutral-600">
                {[row.supplier_name, showDates(row.received_on), row.number && row.order_number, row.delivery_note && t('purchasing.receipts.noteNumber', { number: row.delivery_note })].filter(Boolean).join(' · ')}
              </p>
            </div>
            {row.value !== null && <strong className="tabular-nums">{amount(row.value, row.base_currency)}</strong>}
          </li>
        ))}
      </ul>
      <Pages page={page} more={!!list.data?.next} onPage={(n) => filter('page', String(n))} />
    </section>
  )
}

function Pages({ page, more, onPage }: { page: number; more: boolean; onPage: (page: number) => void }) {
  const { t } = useTranslation()
  if (page === 1 && !more) return null
  return (
    <div className="flex gap-2">
      <Button disabled={page === 1} onClick={() => onPage(page - 1)}>{t('common.previous')}</Button>
      <Button disabled={!more} onClick={() => onPage(page + 1)}>{t('common.next')}</Button>
    </div>
  )
}

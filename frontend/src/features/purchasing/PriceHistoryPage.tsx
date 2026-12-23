import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ReportBlock } from '@/components/ReportBlock'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { quantity } from '@/features/inventory/model'
import { showDates } from '@/lib/dates'
import { PriceChart } from './PriceChart'
import { figure, type PriceHistory } from './model'

/** E145 : chaque prix reçu d'un article, comparé en unité de stock (Achats, 10.2). */
export function PriceHistoryPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const item = params.get('item') ?? ''
  const found = useHereQuery<PriceHistory>(`purchasing/price-history${item ? `?${new URLSearchParams({ item })}` : ''}`)
  const h = (key: string, options = {}) => t(`purchasing.history.${key}`, options)
  const title = h('title')
  if (!establishmentId) return <AdminPage title={title} back="/rapports-achats"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  const unit = data?.items.find((i) => i.id === item)?.unit
  const per = unit ? t(`inventory.units.${unit}`) : ''
  return (
    <AdminPage wide title={title} back="/rapports-achats" subtitle={h('help')} loading={found.isPending} error={found.error}>
      {data && (data.items.length === 0 ? <p>{h('none')}</p> : (
        <Select label={t('purchasing.report.item')} value={item} onChange={(e) => setParams(e.target.value ? { item: e.target.value } : {}, { replace: true })}>
          <option value="">{t('purchasing.choose')}</option>
          {data.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </Select>
      ))}
      {data && data.prices.length > 0 && (
        <>
          <section className="card min-w-0 space-y-3" aria-label={h('curve')}>
            <h2 className="text-base font-semibold">{h('curveOf', { currency: data.currency, unit: per })}</h2>
            <PriceChart prices={data.prices} suppliers={data.suppliers} format={(value) => `${figure(String(value))} ${data.currency}`} />
          </section>
          <ReportBlock title={h('compared')} figures={3} heads={[t('purchasing.supplier'), h('lastOn'), h('purchases'), h('average'), h('last')]}
            rows={data.suppliers.map((s) => [s.supplier, showDates(s.last_day), s.purchases, figure(s.average_price), figure(s.last_price)])} />
          <ReportBlock title={h('all')} figures={3} heads={[t('purchasing.report.date'), t('purchasing.supplier'), t('purchasing.report.quantity'), h('paid'), h('inMain', { currency: data.currency })]}
            rows={[...data.prices].reverse().map((p) => [
              canHere('goods_receipt.view') ? <Link key="d" className="underline" to={`/receptions/${p.receipt_id}`}>{showDates(p.day)}</Link> : showDates(p.day),
              p.supplier, quantity(p.quantity, per), `${figure(p.price)} ${p.currency}`, figure(p.main_price),
            ])} />
        </>
      )}
    </AdminPage>
  )
}

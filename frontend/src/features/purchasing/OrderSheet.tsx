import { useTranslation } from 'react-i18next'
import { Badge, CardTitle } from '@/components/ui'
import { quantity } from '@/features/inventory/model'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ORDER_TONES, figure, type Order, type OrderVersion } from './model'

const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** État d'une commande ; un achat direct refusé n'est pas un brouillon comme un autre. */
export function OrderStatus({ order }: { order: Pick<Order, 'status' | 'direct'> }) {
  const { t } = useTranslation()
  if (order.direct && order.status === 'brouillon') return <Badge tone="critical">{t('purchasing.direct.refused')}</Badge>
  return <Badge tone={ORDER_TONES[order.status]}>{t(`purchasing.orders.statuses.${order.status}`)}</Badge>
}

/** Totaux d'une version, une ligne par taxe ; `fresh` : ceux du dernier enregistrement. */
export function OrderTotals({ version, currency, fresh }: { version: OrderVersion; currency: string; fresh?: boolean }) {
  const { t } = useTranslation()
  const taxes = new Map<string, number>()
  for (const row of [...version.lines, ...version.fees]) {
    if (!row.tax_id) continue
    const name = t('purchasing.orders.taxRate', { name: row.tax_name, rate: quantity(row.tax_rate) })
    taxes.set(name, (taxes.get(name) ?? 0) + Number(row.total_tax))
  }
  const converted = version.base_total !== null && version.base_currency !== currency
  return (
    <div className="space-y-2">
      <dl className="ml-auto grid max-w-sm grid-cols-2 gap-1 text-right tabular-nums">
        <dt className="text-left">{t('purchasing.orders.totalHt')}</dt><dd>{amount(version.total_ht, currency)}</dd>
        {[...taxes].map(([name, value]) => <div key={name} className="contents"><dt className="text-left">{name}</dt><dd>{amount(value, currency)}</dd></div>)}
        <dt className="text-left font-semibold">{t('purchasing.orders.total')}</dt><dd className="font-semibold">{amount(version.total, currency)}</dd>
        {converted && <><dt className="text-left text-sm text-neutral-600">{t('purchasing.orders.baseTotal')}</dt><dd className="text-sm text-neutral-600">{amount(version.base_total, version.base_currency)}</dd></>}
      </dl>
      {fresh && <p className="text-right text-sm text-neutral-600">{t('purchasing.orders.totalsHelp')}</p>}
    </div>
  )
}

/** Contenu d'une version, en lecture. */
export function OrderSheet({ order, version: v }: { order: Order; version: OrderVersion }) {
  const { t } = useTranslation()
  const facts = [
    [t('purchasing.orders.warehouse'), v.warehouse_name],
    [t('purchasing.orders.expectedOn'), v.expected_on && showDates(v.expected_on)],
    [t('purchasing.term'), v.payment_term_name],
    [t('purchasing.orders.note'), v.note],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-4">
      <CardTitle action={<Badge>{t(`purchasing.orders.versionStatuses.${v.status}`)}</Badge>}>{t('purchasing.orders.version', { number: v.number })}</CardTitle>
      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {facts.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <ul className="divide-y">
        {v.lines.map((l) => {
          const stockUnit = l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : ''
          const unit = l.unit || stockUnit
          const last = l.increase !== null && Number(l.increase) !== 0
          return (
            <li key={l.line_key} className="flex flex-wrap items-start justify-between gap-3 py-3">
              <div>
                <p><strong>{l.label}</strong></p>
                <p className="text-sm text-neutral-600">
                  {[
                    order.priced && l.unit_price !== null
                      ? t('purchasing.orders.lineDetail', { quantity: quantity(l.quantity, unit), price: figure(l.unit_price), currency: order.currency })
                      : quantity(l.quantity, unit),
                    l.unit && stockUnit && Number(l.factor) !== 1 && t('purchasing.pack', { unit: l.unit, factor: quantity(l.factor, stockUnit) }),
                    Number(l.discount_percent) > 0 && t('purchasing.orders.discounted', { percent: quantity(l.discount_percent) }),
                    l.tax_id && t('purchasing.orders.taxRate', { name: l.tax_name, rate: quantity(l.tax_rate) }),
                    l.reference && t('purchasing.ref', { reference: l.reference }),
                    l.expected_on && t('purchasing.orders.expectedFor', { date: showDates(l.expected_on) }),
                  ].filter(Boolean).join(' · ')}
                </p>
                {Number(l.received) > 0 && <p className="text-sm text-neutral-600">{t('purchasing.receipts.alreadyReceived', { quantity: quantity(l.received, unit) })}</p>}
                {l.stock !== null && (
                  <p className="text-sm text-neutral-600">
                    {t('purchasing.orders.marks', { stock: quantity(l.stock), incoming: quantity(l.incoming ?? 0), unit: stockUnit })}
                    {last && ` · ${t('purchasing.orders.sinceLast', { percent: `${Number(l.increase) > 0 ? '+' : ''}${quantity(l.increase!)}`, supplier: l.last_supplier })}`}
                  </p>
                )}
              </div>
              {l.total_ht !== null && <span className="tabular-nums">{amount(l.total_ht, order.currency)}</span>}
            </li>
          )
        })}
        {v.fees.map((f, i) => (
          <li key={`${f.kind}${i}`} className="flex flex-wrap justify-between gap-3 py-3">
            <span>{t(`purchasing.orders.feeKinds.${f.kind}`)}</span>
            {f.amount !== null && <span className="tabular-nums">{amount(f.amount, order.currency)}</span>}
          </li>
        ))}
      </ul>
      {order.priced ? <OrderTotals version={v} currency={order.currency} /> : <p>{t('purchasing.orders.pricesHidden')}</p>}
      {v.sendings.length > 0 && (
        <ul className="space-y-1 text-sm">
          {v.sendings.map((s) => (
            <li key={s.id}>
              {t(`purchasing.orders.sendings.${s.kind}`, { channel: t(`purchasing.orders.channels.${s.channel}`), name: s.sent_by, date: s.sent_on ? showDates(s.sent_on) : moment(s.created_at) })}
              {s.email && ` (${s.email})`} <Badge tone={s.status === 'envoye' ? 'good' : s.status === 'echec' ? 'critical' : 'warning'}>{t(`purchasing.orders.sendingStatuses.${s.status}`)}</Badge>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** Accords et refus de chaque version, avec leur commentaire (RG-APP-07). */
export function OrderAnswers({ order }: { order: Order }) {
  const { t } = useTranslation()
  if (order.answers.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('purchasing.orders.circuit')}</CardTitle>
      <ul className="divide-y">
        {order.answers.map((a, i) => (
          <li key={i} className="py-3">
            <p>{t('purchasing.orders.version', { number: a.version })} · {t('circuits.step', { position: a.position, role: a.role })}{' : '}
              <strong>{t(`purchasing.orders.outcomes.${a.outcome}`)}</strong></p>
            {a.decided_at && <p className="text-sm text-neutral-600">{[`${a.person}, ${moment(a.decided_at)}`, a.comment].filter(Boolean).join(' — ')}</p>}
          </li>
        ))}
      </ul>
    </section>
  )
}

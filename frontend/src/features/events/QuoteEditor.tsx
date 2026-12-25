import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER } from '@/features/inventory/model'
import { Area, Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { span } from './model'
import { FAMILIES, draftOfLine, draftOfService, estimate, lineBody, lineDraft, usualFamily, type LineDraft, type Offers, type Quote, type RoomPrice } from './quote'

/** Brouillon d'une version : lignes, forfaits, prix des salles, conditions. */
export function QuoteEditor({ quote, onDirty, onReload }: { quote: Quote; onDirty: (dirty: boolean) => void; onReload: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const offers = useHereQuery<Offers>('events/offers')
  const rooms = useHereQuery<RoomPrice[]>(`events/bookings/${quote.booking_id}/room-prices`)
  const [head, setHead] = useState({ guests: String(quote.guests), valid_until: quote.valid_until ?? '', terms_id: quote.terms_id ?? '', note: quote.note })
  const [lines, setLines] = useState<LineDraft[]>(() => quote.lines.map(draftOfLine))
  const [next, setNext] = useState(1)
  // Celle qui a servi à remplir l'écran : si quelqu'un d'autre a enregistré, le serveur refuse d'écraser.
  const [version] = useState(quote.version)
  const costs = canHere('event_quote.view_margin')
  const save = useOrgMutation<Quote>(() => ({
    path: `events/quotes/${quote.id}`, method: 'PATCH', here: true,
    body: { version, guests: Number(head.guests), valid_until: head.valid_until || null, terms_id: head.terms_id || null, note: head.note, lines: lines.map((l) => lineBody(l, costs)) },
  }), onReload)
  if (!offers.data || !rooms.data) return offers.error || rooms.error ? <ErrorMessage error={offers.error ?? rooms.error} /> : <Loading />
  const setup = offers.data
  const change = (values: Partial<typeof head>) => { setHead({ ...head, ...values }); onDirty(true) }
  const write = (rows: LineDraft[]) => { setLines(rows); onDirty(true) }
  const patch = (key: string, values: Partial<LineDraft>) => write(lines.map((l) => (l.key === key ? { ...l, ...values } : l)))
  function add(...rows: ((key: string) => LineDraft)[]) {
    write([...lines, ...rows.map((make, i) => make(`n${next + i}`))])
    setNext(next + rows.length)
  }
  function addPackage(id: string) {
    const found = setup.packages.find((p) => p.id === id)
    if (!found) return
    add(...found.lines.flatMap((l) => {
      const service = setup.services.find((s) => s.id === l.service_id)
      return service ? [(key: string) => draftOfService(service, key, { package: found.name, quantity: l.quantity, ...(l.unit_price === null ? {} : { unit_price: String(Number(l.unit_price)) }) })] : []
    }))
  }
  const roomName = (r: RoomPrice) => `${r.space}, ${span(r.starts_at, r.ends_at)}`
  // Les conditions archivées depuis restent choisies tant qu'on n'en prend pas d'autres.
  const terms = setup.terms.some((x) => x.id === head.terms_id) || !head.terms_id ? setup.terms : [...setup.terms, { id: head.terms_id, name: quote.terms_name }]
  const billed = lines.filter((l) => l.family !== 'hebergement').reduce((sum, l) => sum + estimate(l, head.guests), 0)
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <section className="space-y-4">
        <CardTitle>{t('banquets.quote.heading')}</CardTitle>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field type="number" min={1} required label={t('banquets.quote.guests')} value={head.guests} onChange={(e) => change({ guests: e.target.value })} />
          <Field type="date" min={setup.today} label={t('banquets.quote.validUntil')} value={head.valid_until} onChange={(e) => change({ valid_until: e.target.value })} />
          <Select label={t('banquets.quote.terms')} value={head.terms_id} onChange={(e) => change({ terms_id: e.target.value })}>
            <option value="">{t('banquets.quote.noTerms')}</option>
            {terms.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
        </div>
        {!head.valid_until && <p className="text-sm text-neutral-600">{t('banquets.quote.validHelp', { count: setup.quote_days })}</p>}
        {setup.terms.length === 0 && <p className="text-sm text-amber-800">{t('banquets.quote.termsMissing')}</p>}
        <Area label={t('banquets.quote.note')} maxLength={2000} value={head.note} onChange={(e) => change({ note: e.target.value })} />
      </section>
      <section className="space-y-4">
        <CardTitle>{t('banquets.quote.lines')}</CardTitle>
        <div className="grid gap-3 sm:grid-cols-3">
          {rooms.data.length > 0 && (
            <Select label={t('banquets.quote.addRoom')} value="" onChange={(e) => {
              const r = rooms.data[Number(e.target.value)]
              add((key) => lineDraft({ key, family: 'salle', label: roomName(r).slice(0, 200), on_date: r.on_date, quantity: r.quantity, unit_price: String(Number(r.unit_price)), sales_family: usualFamily(setup, 'salle') }))
            }}>
              <option value="">{t('banquets.choose')}</option>
              {rooms.data.map((r, i) => <option key={i} value={i}>{[roomName(r), t(`banquets.units.${r.unit}`), r.season, amount(r.unit_price, setup.currency)].filter(Boolean).join(' · ')}</option>)}
            </Select>
          )}
          {setup.services.length > 0 && (
            <Select label={t('banquets.quote.addService')} value="" onChange={(e) => { const s = setup.services.find((x) => x.id === e.target.value); if (s) add((key) => draftOfService(s, key)) }}>
              <option value="">{t('banquets.choose')}</option>
              {FAMILIES.map((f) => setup.services.some((s) => s.family === f) && (
                <optgroup key={f} label={t(`banquets.quote.families.${f}`)}>{setup.services.filter((s) => s.family === f).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}</optgroup>
              ))}
            </Select>
          )}
          {setup.packages.length > 0 && (
            <Select label={t('banquets.quote.addPackage')} value="" onChange={(e) => addPackage(e.target.value)}>
              <option value="">{t('banquets.choose')}</option>
              {setup.packages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
          )}
        </div>
        {rooms.data.length === 0 && <p className="text-sm text-neutral-600">{t('banquets.quote.noRoomPrice')}</p>}
        {lines.length === 0 && <p>{t('banquets.quote.noLine')}</p>}
        <ul className="divide-y">
          {lines.map((l) => <Line key={l.key} line={l} guests={head.guests} offers={setup} costs={costs} onChange={(values) => patch(l.key, values)} onRemove={() => write(lines.filter((x) => x.key !== l.key))} />)}
        </ul>
        <Button onClick={() => add((key) => lineDraft({ key, sales_family: usualFamily(setup, 'materiel') }))}>{t('banquets.quote.addFree')}</Button>
        <p>{t('banquets.quote.estimate', { amount: amount(billed, quote.currency) })}</p>
        <ErrorMessage error={save.error} />
        {quote.version !== version && !save.isPending && <p className="text-sm text-amber-800">{t('banquets.quote.changedElsewhere')} <Button onClick={onReload}>{t('banquets.quote.reload')}</Button></p>}
        <Button type="submit" variant="primary" disabled={save.isPending}>{t('banquets.quote.save')}</Button>
      </section>
    </form>
  )
}

function Line({ line, guests, offers, costs, onChange, onRemove }: { line: LineDraft; guests: string; offers: Offers; costs: boolean; onChange: (values: Partial<LineDraft>) => void; onRemove: () => void }) {
  const { t } = useTranslation()
  const name = line.label || t('banquets.quote.freeLine')
  const lodging = line.family === 'hebergement'
  return (
    <li className="space-y-3 py-4" role="group" aria-label={name}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p><strong>{name}</strong>{line.package && <span className="text-sm text-neutral-600"> · {line.package}</span>}
          <span className="block text-sm text-neutral-600">{amount(estimate(line, guests), offers.currency)}{lodging && ` · ${t('banquets.quote.lodgingHelp')}`}</span></p>
        <Button aria-label={t('banquets.removeNamed', { name })} onClick={onRemove}>{t('banquets.remove')}</Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label={t('banquets.quote.label')} required maxLength={200} value={line.label} onChange={(e) => onChange({ label: e.target.value })} />
        <Select label={t('banquets.quote.family')} value={line.family} onChange={(e) => { const family = e.target.value as LineDraft['family']; onChange({ family, sales_family: usualFamily(offers, family) || line.sales_family, ...(family === 'hebergement' ? { discount_percent: '' } : {}) }) }}>
          {FAMILIES.map((f) => <option key={f} value={f}>{t(`banquets.quote.families.${f}`)}</option>)}
        </Select>
        <SalesFamily offers={offers} value={line.sales_family} onChange={(sales_family) => onChange({ sales_family })} />
        <Field inputMode="decimal" pattern={NUMBER} required label={t(line.per_person ? 'banquets.quote.quantityEach' : 'banquets.quote.quantity')} value={line.quantity} onChange={(e) => onChange({ quantity: e.target.value })} />
        <Field inputMode="decimal" pattern={NUMBER} required label={t('banquets.quote.price', { currency: offers.currency })} value={line.unit_price} onChange={(e) => onChange({ unit_price: e.target.value })} />
        {!lodging && <Field inputMode="decimal" pattern={NUMBER} label={t('banquets.quote.discount')} value={line.discount_percent} onChange={(e) => onChange({ discount_percent: e.target.value })} />}
        <Field type="date" label={t('banquets.quote.onDate')} value={line.on_date} onChange={(e) => onChange({ on_date: e.target.value })} />
        {(costs || line.family === 'prestataire') && <Field inputMode="decimal" pattern={NUMBER} label={t('banquets.quote.cost', { currency: offers.currency })} value={line.cost} onChange={(e) => onChange({ cost: e.target.value })} />}
        <Tick label={t('banquets.quote.perPerson')} checked={line.per_person} onChange={(per_person) => onChange({ per_person })} />
      </div>
    </li>
  )
}

export function SalesFamily({ offers, value, onChange }: { offers: Offers; value: string; onChange: (code: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={t('banquets.quote.salesFamily')} required value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('banquets.choose')}</option>
      {offers.sales_families.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
    </Select>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, plain } from '@/features/inventory/model'
import { Area, Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { FAMILIES, decimal, optional, usualFamily, type Family, type Offers, type Package, type Service, type Terms } from './quote'
import { SalesFamily } from './QuoteEditor'

const TABS = ['prestations', 'forfaits', 'conditions'] as const
type Act = { path?: string; method?: string; body: unknown }
const useWrite = (path: string, onDone?: () => void) => useOrgMutation<Offers, Act>((act) => ({ path: `events/${path}${act.path ?? ''}`, here: true, method: act.method, body: act.body }), onDone)

/** E210 : prestations, forfaits, échéanciers et barèmes d'annulation. */
export function OffersPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [archived, setArchived] = useState(false)
  const [open, setOpen] = useState('')
  const found = useHereQuery<Offers>(`events/offers${archived ? '?archived=1' : ''}`)
  const tab = TABS.find((x) => x === params.get('view')) ?? 'prestations'
  const title = t('menu.banquets.offers')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const offers = found.data
  const close = () => setOpen('')
  const names = { prestations: ['services', 'newService', 'noService'], forfaits: ['packages', 'newPackage', 'noPackage'], conditions: ['terms', 'newTerms', 'noTerms'] } as const
  const [path, adding, empty] = names[tab]
  const form = (row?: Service | Package | Terms) => {
    if (!offers) return null
    if (tab === 'prestations') return <ServiceForm offers={offers} row={row as Service | undefined} onDone={close} />
    if (tab === 'forfaits') return <PackageForm offers={offers} row={row as Package | undefined} onDone={close} />
    return <TermsForm row={row as Terms | undefined} first={offers.terms.length === 0} onDone={close} />
  }
  const blocked = tab === 'forfaits' && offers?.services.every((s) => s.status !== 'actif')
  return (
    <AdminPage title={title}>
      <div role="tablist" className="tabs">
        {TABS.map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={tab === name} onClick={() => { close(); setParams({ view: name }, { replace: true }) }}>{t(`banquets.offers.tabs.${name}`)}</button>)}
      </div>
      {!offers ? found.error ? <ErrorMessage error={found.error} /> : <Loading /> : (
        <section className="space-y-4">
          <CardTitle action={!blocked && <Button variant="primary" onClick={() => setOpen(open === 'new' ? '' : 'new')}>{t(open === 'new' ? 'common.cancel' : `banquets.offers.${adding}`)}</Button>}>{t(`banquets.offers.tabs.${tab}`)}</CardTitle>
          {blocked && <p>{t('banquets.offers.packageNeedsService')}</p>}
          {tab === 'conditions' && <p className="text-sm text-neutral-600">{t('banquets.offers.copyHelp')}</p>}
          {open === 'new' && form()}
          <Tick label={t('banquets.offers.showArchived')} checked={archived} onChange={setArchived} />
          {offers[path].length === 0 && <p>{t(`banquets.offers.${empty}`)}</p>}
          <ul className="divide-y">
            {offers[path].map((row) => (
              <li key={row.id} className="space-y-2 py-3">
                <Shown offers={offers} row={row} />
                <Actions path={path} row={row} open={open === row.id} onToggle={() => setOpen(open === row.id ? '' : row.id)} />
                {open === row.id && form(row)}
              </li>
            ))}
          </ul>
        </section>
      )}
    </AdminPage>
  )
}

const nameOf = (row: Service | Package | Terms) => ('label' in row ? row.label : row.name)

function Shown({ offers, row }: { offers: Offers; row: Service | Package | Terms }) {
  const { t } = useTranslation()
  let details: (string | false | null)[]
  if ('label' in row) {
    details = [t(`banquets.quote.families.${row.family}`), `${amount(row.unit_price, offers.currency)}${row.per_person ? ` ${t('banquets.quote.eachShown')}` : ''}`, row.cost !== null && t('banquets.quote.costShown', { amount: amount(row.cost, offers.currency) }), offers.sales_families.find((f) => f.code === row.sales_family)?.name ?? row.sales_family]
  } else if ('lines' in row) {
    details = row.lines.map((l) => `${Number(l.quantity).toLocaleString('fr-FR')} × ${l.label}${l.unit_price === null ? '' : ` (${amount(l.unit_price, offers.currency)})`}`)
  } else {
    details = [
      ...row.schedule.map((s) => t(s.moment === 'signature' ? 'banquets.offers.depositShown' : 'banquets.offers.depositBefore', { percent: Number(s.percent), days: s.days })),
      ...row.cancellation.map((s) => t('banquets.offers.stepShown', { days: s.from_days, cost: s.kind === 'acompte' ? t('banquets.offers.penalties.acompte').toLowerCase() : t('banquets.offers.penaltyShown', { percent: Number(s.percent) }) })),
    ]
  }
  return (
    <>
      <p className="flex flex-wrap items-center gap-2"><strong>{nameOf(row)}</strong>
        {'is_default' in row && row.is_default && <Badge tone="info">{t('banquets.offers.default')}</Badge>}
        {row.status === 'archive' && <Badge>{t('banquets.offers.archived')}</Badge>}</p>
      <p className="text-sm text-neutral-600">{details.filter(Boolean).join(' · ')}</p>
    </>
  )
}

function Actions({ path, row, open, onToggle }: { path: string; row: Service | Package | Terms; open: boolean; onToggle: () => void }) {
  const { t } = useTranslation()
  const act = useWrite(`${path}/${row.id}`)
  const active = row.status === 'actif'
  const name = nameOf(row)
  return (
    <>
      <div className="flex flex-wrap gap-2">
        {active && <Button aria-label={t('banquets.editNamed', { name })} onClick={onToggle}>{t(open ? 'common.cancel' : 'banquets.edit')}</Button>}
        <Button disabled={act.isPending} aria-label={t(active ? 'banquets.offers.archiveNamed' : 'banquets.offers.restoreNamed', { name })} onClick={() => act.mutate({ path: '/archive', body: { version: row.version, archived: active } })}>{t(active ? 'banquets.offers.archive' : 'banquets.offers.restore')}</Button>
      </div>
      <ErrorMessage error={act.error} />
    </>
  )
}

function ServiceForm({ offers, row, onDone }: { offers: Offers; row?: Service; onDone: () => void }) {
  const { t } = useTranslation()
  const [v, setV] = useState(() => ({
    label: row?.label ?? '', family: row?.family ?? ('materiel' as Family), per_person: row?.per_person ?? false, unit_price: plain(row?.unit_price), cost: plain(row?.cost), sales_family: row?.sales_family ?? usualFamily(offers, 'materiel'),
  }))
  const save = useWrite(row ? `services/${row.id}` : 'services', onDone)
  const set = (values: Partial<typeof v>) => setV({ ...v, ...values })
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({ method: row ? 'PUT' : 'POST', body: { ...v, unit_price: decimal(v.unit_price), cost: optional(v.cost), ...(row ? { version: row.version } : {}) } })
    }}>
      <Field label={t('banquets.quote.label')} required maxLength={200} value={v.label} onChange={(e) => set({ label: e.target.value })} />
      <Select label={t('banquets.quote.family')} value={v.family} onChange={(e) => { const family = e.target.value as Family; set({ family, sales_family: usualFamily(offers, family) || v.sales_family }) }}>
        {FAMILIES.map((f) => <option key={f} value={f}>{t(`banquets.quote.families.${f}`)}</option>)}
      </Select>
      <Field inputMode="decimal" pattern={NUMBER} required label={t('banquets.offers.usualPrice', { currency: offers.currency })} value={v.unit_price} onChange={(e) => set({ unit_price: e.target.value })} />
      <Tick label={t('banquets.quote.perPerson')} checked={v.per_person} onChange={(per_person) => set({ per_person })} />
      <SalesFamily offers={offers} value={v.sales_family} onChange={(sales_family) => set({ sales_family })} />
      <Field inputMode="decimal" pattern={NUMBER} label={t('banquets.offers.usualCost', { currency: offers.currency })} value={v.cost} onChange={(e) => set({ cost: e.target.value })} />
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('banquets.save')}</Button>
    </form>
  )
}

function PackageForm({ offers, row, onDone }: { offers: Offers; row?: Package; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(row?.name ?? '')
  const [lines, setLines] = useState(() => (row ? row.lines.map((l, key) => ({ key, service_id: l.service_id, quantity: plain(l.quantity), unit_price: plain(l.unit_price) })) : [{ key: 0, service_id: '', quantity: '1', unit_price: '' }]))
  const save = useWrite(row ? `packages/${row.id}` : 'packages', onDone)
  const patch = (key: number, values: Partial<(typeof lines)[number]>) => setLines(lines.map((l) => (l.key === key ? { ...l, ...values } : l)))
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({ method: row ? 'PUT' : 'POST', body: { name, lines: lines.map((l) => ({ service_id: l.service_id, quantity: decimal(l.quantity), unit_price: optional(l.unit_price) })), ...(row ? { version: row.version } : {}) } })
    }}>
      <Field label={t('banquets.name')} required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
      {lines.map((l, i) => (
        <fieldset key={l.key} className="grid items-end gap-3 sm:grid-cols-4">
          <legend className="text-sm font-medium">{t('banquets.offers.lineNamed', { position: i + 1 })}</legend>
          <Select label={t('banquets.offers.service')} required value={l.service_id} onChange={(e) => patch(l.key, { service_id: e.target.value })}>
            <option value="">{t('banquets.choose')}</option>
            {offers.services.filter((s) => s.status === 'actif' || s.id === l.service_id).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
          </Select>
          <Field inputMode="decimal" pattern={NUMBER} required label={t('banquets.quote.quantity')} value={l.quantity} onChange={(e) => patch(l.key, { quantity: e.target.value })} />
          <Field inputMode="decimal" pattern={NUMBER} label={t('banquets.offers.packagePrice', { currency: offers.currency })} value={l.unit_price} onChange={(e) => patch(l.key, { unit_price: e.target.value })} />
          <Button aria-label={t('banquets.removeNamed', { name: t('banquets.offers.lineNamed', { position: i + 1 }) })} onClick={() => setLines(lines.filter((x) => x.key !== l.key))}>{t('banquets.remove')}</Button>
        </fieldset>
      ))}
      <p className="text-sm text-neutral-600">{t('banquets.offers.packagePriceHelp')}</p>
      <Button onClick={() => setLines([...lines, { key: Math.max(-1, ...lines.map((l) => l.key)) + 1, service_id: '', quantity: '1', unit_price: '' }])}>{t('banquets.offers.addToPackage')}</Button>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending || lines.length === 0}>{t('banquets.save')}</Button>
    </form>
  )
}

type Deposit = { key: number; percent: string; moment: 'signature' | 'avant'; days: string }
type Step = { key: number; from_days: string; kind: 'acompte' | 'pourcentage'; percent: string }
/** Exemples des spécifications (9.4 et 9.5) : un point de départ, à régler par l'établissement. */
const DEPOSITS: Deposit[] = [{ key: 0, percent: '40', moment: 'signature', days: '' }, { key: 1, percent: '40', moment: 'avant', days: '30' }]
const STEPS: Step[] = [{ key: 0, from_days: '61', kind: 'acompte', percent: '' }, { key: 1, from_days: '15', kind: 'pourcentage', percent: '50' }, { key: 2, from_days: '0', kind: 'pourcentage', percent: '100' }]
const nextKey = (rows: { key: number }[]) => Math.max(-1, ...rows.map((r) => r.key)) + 1

function TermsForm({ row, first, onDone }: { row?: Terms; first: boolean; onDone: () => void }) {
  const { t } = useTranslation()
  const [v, setV] = useState({ name: row?.name ?? '', is_default: row?.is_default ?? first, rules: row?.rules ?? '', conditions: row?.conditions ?? '' })
  const [deposits, setDeposits] = useState<Deposit[]>(() => row?.schedule.map((s, key) => ({ key, percent: plain(s.percent), moment: s.moment, days: s.days ? String(s.days) : '' })) ?? DEPOSITS)
  const [steps, setSteps] = useState<Step[]>(() => row?.cancellation.map((s, key) => ({ key, from_days: String(s.from_days), kind: s.kind, percent: plain(s.percent) })) ?? STEPS)
  const save = useWrite(row ? `terms/${row.id}` : 'terms', onDone)
  const deposit = (key: number, values: Partial<Deposit>) => setDeposits(deposits.map((d) => (d.key === key ? { ...d, ...values } : d)))
  const step = (key: number, values: Partial<Step>) => setSteps(steps.map((s) => (s.key === key ? { ...s, ...values } : s)))
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({ method: row ? 'PUT' : 'POST', body: {
        ...v, ...(row ? { version: row.version } : {}),
        schedule: deposits.map((d) => ({ percent: decimal(d.percent), moment: d.moment, days: d.moment === 'avant' ? Number(d.days) : null })),
        cancellation: steps.map((s) => ({ from_days: Number(s.from_days), kind: s.kind, percent: s.kind === 'pourcentage' ? decimal(s.percent) : null })),
      } })
    }}>
      {!row && <p className="text-sm text-amber-800">{t('banquets.offers.exampleHelp')}</p>}
      <Field label={t('banquets.name')} required maxLength={120} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />
      <Tick label={t('banquets.offers.isDefault')} checked={v.is_default} onChange={(is_default) => setV({ ...v, is_default })} />
      <h3 className="font-semibold">{t('banquets.offers.schedule')}</h3>
      {deposits.map((d, i) => (
        <fieldset key={d.key} className="grid items-end gap-3 sm:grid-cols-4">
          <legend className="text-sm font-medium">{t('banquets.offers.depositNamed', { position: i + 1 })}</legend>
          <Field inputMode="decimal" pattern={NUMBER} required label={t('banquets.offers.percent')} value={d.percent} onChange={(e) => deposit(d.key, { percent: e.target.value })} />
          <Select label={t('banquets.offers.moment')} value={d.moment} onChange={(e) => deposit(d.key, { moment: e.target.value as Deposit['moment'] })}>
            {(['signature', 'avant'] as const).map((m) => <option key={m} value={m}>{t(`banquets.offers.moments.${m}`)}</option>)}
          </Select>
          {d.moment === 'avant' && <Field type="number" min={1} max={3650} required label={t('banquets.offers.days')} value={d.days} onChange={(e) => deposit(d.key, { days: e.target.value })} />}
          <Button aria-label={t('banquets.removeNamed', { name: t('banquets.offers.depositNamed', { position: i + 1 }) })} onClick={() => setDeposits(deposits.filter((x) => x.key !== d.key))}>{t('banquets.remove')}</Button>
        </fieldset>
      ))}
      <p className="text-sm text-neutral-600">{t('banquets.offers.balanceHelp')}</p>
      <Button onClick={() => setDeposits([...deposits, { key: nextKey(deposits), percent: '', moment: deposits.length ? 'avant' : 'signature', days: '' }])}>{t('banquets.offers.addDeposit')}</Button>
      <h3 className="font-semibold">{t('banquets.offers.cancellation')}</h3>
      <p className="text-sm text-neutral-600">{t('banquets.offers.cancellationHelp')}</p>
      {steps.map((s, i) => (
        <fieldset key={s.key} className="grid items-end gap-3 sm:grid-cols-4">
          <legend className="text-sm font-medium">{t('banquets.offers.stepNamed', { position: i + 1 })}</legend>
          <Field type="number" min={0} max={3650} required label={t('banquets.offers.fromDays')} value={s.from_days} onChange={(e) => step(s.key, { from_days: e.target.value })} />
          <Select label={t('banquets.offers.penalty')} value={s.kind} onChange={(e) => step(s.key, { kind: e.target.value as Step['kind'] })}>
            {(['acompte', 'pourcentage'] as const).map((k) => <option key={k} value={k}>{t(`banquets.offers.penalties.${k}`)}</option>)}
          </Select>
          {s.kind === 'pourcentage' && <Field inputMode="decimal" pattern={NUMBER} required label={t('banquets.offers.percent')} value={s.percent} onChange={(e) => step(s.key, { percent: e.target.value })} />}
          <Button aria-label={t('banquets.removeNamed', { name: t('banquets.offers.stepNamed', { position: i + 1 }) })} onClick={() => setSteps(steps.filter((x) => x.key !== s.key))}>{t('banquets.remove')}</Button>
        </fieldset>
      ))}
      <Button onClick={() => setSteps([...steps, { key: nextKey(steps), from_days: '0', kind: 'pourcentage', percent: '' }])}>{t('banquets.offers.addStep')}</Button>
      <Area label={t('banquets.offers.rules')} maxLength={10000} value={v.rules} onChange={(e) => setV({ ...v, rules: e.target.value })} />
      <Area label={t('banquets.offers.conditions')} maxLength={10000} value={v.conditions} onChange={(e) => setV({ ...v, conditions: e.target.value })} />
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('banquets.save')}</Button>
    </form>
  )
}

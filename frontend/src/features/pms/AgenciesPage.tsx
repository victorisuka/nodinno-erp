import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { CustomerChooser, type Chosen } from './ReservationsPages'

type Schemas = components['schemas']
type Agency = Schemas['Agency']
type Rate = { plan_id: string | null; room_type_id: string | null; percent: string }
type Commission = Schemas['Commission']
type Account = Schemas['CompanyAccount']
type Plan = Schemas['RatePlan']
type RoomType = Schemas['RoomType']
const TABS = ['commissions', 'agencies', 'companies'] as const

/** E77 Agences et sociétés : commissions à payer, conditions, plafonds de crédit. */
export function AgenciesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [tab, setTab] = useState<(typeof TABS)[number]>('commissions')
  if (!establishmentId) return <AdminPage title={t('menu.pms.agencies')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pms.agencies')}>
      <div role="tablist" className="flex flex-wrap gap-2">
        {TABS.map((key) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key}
            className={`rounded border px-3 py-1 ${tab === key ? 'bg-neutral-900 text-white' : ''}`} onClick={() => setTab(key)}>
            {t(`agencies.tabs.${key}`)}
          </button>
        ))}
      </div>
      {tab === 'commissions' && <Commissions />}
      {tab === 'agencies' && <Agencies />}
      {tab === 'companies' && <Companies />}
    </AdminPage>
  )
}

function Commissions() {
  const { t } = useTranslation()
  const [status, setStatus] = useState('a_payer')
  const [agencyId, setAgencyId] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const agencies = useHereQuery<Agency[]>('pms/agencies')
  const list = useHereQuery<Commission[]>(`pms/commissions?status=${status}&agency=${agencyId}`)
  const settle = useOrgMutation<Commission[], Record<string, string>>((v) => ({
    path: 'pms/commissions/settle', here: true,
    body: { commission_ids: chosen, settlement: v.settlement, reference: v.reference ?? '' },
  }), () => setChosen([]))
  const cancel = useOrgMutation<Commission, { id: string; reason: string }>(({ id, reason }) => ({
    path: `pms/commissions/${id}/cancel`, here: true, body: { reason },
  }), () => setChosen([]))
  const rows = list.data ?? []
  const picked = rows.filter((c) => chosen.includes(c.id))
  const totals = Object.entries(picked.reduce<Record<string, number>>((all, c) => ({ ...all, [c.currency]: (all[c.currency] ?? 0) + Number(c.amount) }), {}))
  return (
    <section className="space-y-3">
      <div className="grid grid-cols-2 gap-2">
        <Select label={t('booking.status')} value={status} onChange={(e) => { setStatus(e.target.value); setChosen([]) }}>
          {['a_payer', 'payee', 'annulee'].map((s) => <option key={s} value={s}>{t(`agencies.statuses.${s}`)}</option>)}
        </Select>
        <Select label={t('agencies.agency')} value={agencyId} onChange={(e) => { setAgencyId(e.target.value); setChosen([]) }}>
          <option value="">{t('common.all')}</option>
          {agencies.data?.map((a) => <option key={a.id} value={a.id}>{a.customer_name}</option>)}
        </Select>
      </div>
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('agencies.noCommission')}</p>}
      <ul className="divide-y">
        {rows.map((c) => (
          <li key={c.id} className="flex gap-2 py-2">
            {c.status === 'a_payer' && (
              <input type="checkbox" aria-label={`${c.reservation_number} ${c.amount}`} checked={chosen.includes(c.id)}
                onChange={(e) => setChosen(e.target.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id))} />
            )}
            <div>
              <p>
                <strong>{amount(c.amount, c.currency)}</strong> · {c.agency_name} ·{' '}
                <Link className="underline" to={`/reservations/${c.reservation_id}`}>{c.reservation_number}</Link>
                {c.kind === 'ajustement' && ` · ${t('agencies.adjustment')}`}
              </p>
              <p className="text-sm text-neutral-600">
                {t('agencies.computed', { percent: Number(c.percent), base: amount(c.base, c.currency), departure: c.departure })}
                {c.settlement && ` · ${t(`agencies.settlements.${c.settlement}`)} ${c.settlement_reference}`}
                {c.reason && ` · ${c.reason}`}
              </p>
              {c.status === 'a_payer' && (
                <button type="button" className="text-sm underline" onClick={() => {
                  const reason = window.prompt(t('agencies.cancelReason'))
                  if (reason?.trim()) cancel.mutate({ id: c.id, reason })
                }}>{t('agencies.cancel')}</button>
              )}
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={cancel.error} />
      {picked.length > 0 && (
        <Form onSubmit={settle.mutate} pending={settle.isPending} error={settle.error} submit={t('agencies.settle')}>
          <p role="status">{t('agencies.selected', { count: picked.length, total: totals.map(([code, value]) => amount(value.toFixed(2), code)).join(', ') })}</p>
          <Select name="settlement" label={t('agencies.settlement')}>
            {['versement', 'deduction'].map((s) => <option key={s} value={s}>{t(`agencies.settlements.${s}`)}</option>)}
          </Select>
          <Field name="reference" label={t('payments.reference')} maxLength={100} />
          <p className="text-sm text-neutral-600">{t('agencies.settleHelp')}</p>
        </Form>
      )}
    </section>
  )
}

function Agencies() {
  const { t } = useTranslation()
  const list = useHereQuery<Agency[]>('pms/agencies')
  const [editing, setEditing] = useState<Agency | 'new' | null>(null)
  return (
    <section className="space-y-3">
      <Button onClick={() => setEditing(editing === 'new' ? null : 'new')}>{t('agencies.new')}</Button>
      {editing && <AgencyForm key={editing === 'new' ? 'new' : editing.id} agency={editing === 'new' ? null : editing} onDone={() => setEditing(null)} />}
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('agencies.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((a) => (
          <li key={a.id} className="py-2">
            <Link className="underline" to={`/clients/${a.customer_id}`}>{a.customer_name}</Link> · {Number(a.commission_percent)} %
            {!a.active && ` · ${t('agencies.inactive')}`}{' '}
            <button type="button" className="underline" onClick={() => setEditing(a)}>{t('booking.edit')}</button>
            {a.rates.map((r) => (
              <span key={`${r.plan_id}-${r.room_type_id}`} className="block text-sm text-neutral-600">
                {[r.plan_code, r.room_type_code].filter(Boolean).join(' + ')} : {Number(r.percent)} %
              </span>
            ))}
          </li>
        ))}
      </ul>
    </section>
  )
}

function AgencyForm({ agency, onDone }: { agency: Agency | null; onDone: () => void }) {
  const { t } = useTranslation()
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const [customer, setCustomer] = useState<Chosen>(agency ? { id: agency.customer_id, name: agency.customer_name } : null)
  const [rates, setRates] = useState<Rate[]>(agency?.rates.map((r) => ({ plan_id: r.plan_id, room_type_id: r.room_type_id, percent: r.percent })) ?? [])
  const save = useOrgMutation<Agency, Record<string, string>>((v) => ({
    path: 'pms/agencies', here: true,
    body: {
      customer_id: customer?.id, commission_percent: v.commission_percent, on_penalty: v.on_penalty === 'on',
      active: v.active === 'on', conditions: v.conditions ?? '', rates,
    },
  }), onDone)
  const change = (index: number, patch: Partial<Rate>) => setRates(rates.map((r, i) => (i === index ? { ...r, ...patch } : r)))
  return (
    <div className="space-y-2 rounded border border-neutral-300 p-3">
      {agency ? <p><strong>{agency.customer_name}</strong></p> : <CustomerChooser label={t('agencies.customer')} chosen={customer} onChoose={setCustomer} />}
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('agencies.save')}>
        <Field name="commission_percent" type="number" min="0" max="100" step="0.01" required label={t('agencies.percent')}
          defaultValue={agency ? Number(agency.commission_percent) : ''} />
        <p className="text-sm font-medium">{t('agencies.exceptions')}</p>
        {rates.map((rate, index) => (
          <fieldset key={index} className="grid grid-cols-3 gap-2">
            <Select label={t('tariffs.plan')} value={rate.plan_id ?? ''} onChange={(e) => change(index, { plan_id: e.target.value || null })}>
              <option value="">{t('common.all')}</option>
              {plans.data?.map((p) => <option key={p.id} value={p.id}>{p.code}</option>)}
            </Select>
            <Select label={t('pms.type')} value={rate.room_type_id ?? ''} onChange={(e) => change(index, { room_type_id: e.target.value || null })}>
              <option value="">{t('common.all')}</option>
              {types.data?.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}
            </Select>
            <Field label="%" type="number" min="0" max="100" step="0.01" required value={rate.percent} onChange={(e) => change(index, { percent: e.target.value })} />
            <button type="button" className="text-left text-sm underline" onClick={() => setRates(rates.filter((_, i) => i !== index))}>{t('groups.removeLine')}</button>
          </fieldset>
        ))}
        <button type="button" className="underline" onClick={() => setRates([...rates, { plan_id: null, room_type_id: null, percent: '' }])}>{t('agencies.addException')}</button>
        <label className="flex gap-2"><input type="checkbox" name="on_penalty" defaultChecked={agency?.on_penalty} /> {t('agencies.onPenalty')}</label>
        <label className="flex gap-2"><input type="checkbox" name="active" defaultChecked={agency?.active ?? true} /> {t('agencies.active')}</label>
        <Field name="conditions" label={t('agencies.conditions')} defaultValue={agency?.conditions} />
      </Form>
    </div>
  )
}

function Companies() {
  const { t } = useTranslation()
  const list = useHereQuery<Account[]>('pms/company-accounts')
  return (
    <section className="space-y-2">
      <p className="text-sm">{t('agencies.companiesHelp')}</p>
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('agencies.noCompany')}</p>}
      <ul className="divide-y">
        {list.data?.map((a) => (
          <li key={a.customer_id} className="py-2">
            <Link className="underline" to={`/clients/${a.customer_id}`}>{a.name}</Link>
            {a.exceeded && <strong className="text-red-700"> · {t('agencies.exceeded')}</strong>}
            <span className="block text-sm text-neutral-600">
              {a.error || t('agencies.account', {
                exposure: amount(a.exposure, a.currency), limit: amount(a.limit, a.currency), available: amount(a.available, a.currency),
              })}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

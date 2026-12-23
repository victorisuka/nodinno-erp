import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { MEALS } from '@/features/pos/model'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type Plan = components['schemas']['RatePlan']
type Season = components['schemas']['Season']
type Rate = components['schemas']['RoomRate']
type Supplement = components['schemas']['Supplement']
type Restriction = components['schemas']['Restriction']
type Source = components['schemas']['Source']
type RoomType = components['schemas']['RoomType']

const TABS = ['plans', 'seasons', 'grid', 'supplements', 'restrictions', 'sources'] as const
const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6]

/** E64 et E65 : plans tarifaires, saisons, grille, suppléments, restrictions, sources (section 4). */
export function TariffsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [tab, setTab] = useState<(typeof TABS)[number]>('grid')
  if (!establishmentId) return <AdminPage title={t('menu.pms.rates')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pms.rates')}>
      <nav className="tabs">
        {TABS.map((name) => (
          <button key={name} type="button" onClick={() => setTab(name)}
            aria-pressed={tab === name} className="tab">
            {t(`tariffs.tabs.${name}`)}
          </button>
        ))}
      </nav>
      {tab === 'plans' && <Plans />}
      {tab === 'seasons' && <Seasons />}
      {tab === 'grid' && <Grid />}
      {tab === 'supplements' && <Supplements />}
      {tab === 'restrictions' && <Restrictions />}
      {tab === 'sources' && <Sources />}
    </AdminPage>
  )
}

function Plans() {
  const { t } = useTranslation()
  const list = useHereQuery<Plan[]>('pms/rate-plans?archived=1')
  const create = useOrgMutation<Plan, Record<string, string>>((v) => ({
    path: 'pms/rate-plans', here: true,
    body: {
      code: v.code, name: v.name,
      translations: v.name_en?.trim() ? { en: v.name_en.trim() } : {},
      inclusions: (v.inclusions ?? '').split(',').map((s) => s.trim()).filter(Boolean),
      discount_percent: v.discount_percent || '0',
      cancellation_hours: Number(v.cancellation_hours || 24),
      penalty_kind: v.penalty_kind, penalty_value: v.penalty_value || '0',
      deposit_kind: v.deposit_kind, deposit_value: v.deposit_value || '0',
      deposit_due_days: Number(v.deposit_due_days || 0),
      meals: MEALS.filter((m) => v[`meal_${m}`] === 'on'),
    },
  }))
  const translate = useOrgMutation<Plan, { plan: Plan; name: string }>(({ plan, name }) => ({
    path: `pms/rate-plans/${plan.id}`, method: 'PATCH', here: true,
    body: { version: plan.version, translations: name ? { en: name.slice(0, 200) } : {} },
  }))
  const include = useOrgMutation<Plan, { plan: Plan; meals: string[] }>(({ plan, meals }) => ({
    path: `pms/rate-plans/${plan.id}`, method: 'PATCH', here: true, body: { version: plan.version, meals },
  }))
  const status = useOrgMutation<Plan, Plan>((p) => ({ path: `pms/rate-plans/${p.id}/${p.status === 'actif' ? 'archive' : 'reactivate'}`, here: true }))
  return (
    <section className="space-y-3">
      <ul className="divide-y text-sm">
        {list.data?.map((p) => (
          <li key={p.id} className="flex items-center justify-between gap-2 py-2">
            <span>
              <strong>{p.code}</strong> · {p.name}
              {p.inclusions.length > 0 && ` · ${p.inclusions.join(', ')}`}
              {p.translations.en && ` · ${t('tariffs.inEnglish', { name: p.translations.en })}`}
              {Number(p.discount_percent) > 0 && ` · ${t('tariffs.discount', { value: Number(p.discount_percent) })}`}
              {' '}· {t(`tariffs.penalty.${p.penalty_kind}`, { hours: p.cancellation_hours, value: Number(p.penalty_value) })}
              {p.deposit_kind !== 'aucun' && ` · ${t(`tariffs.deposit.${p.deposit_kind}`, { value: Number(p.deposit_value), days: p.deposit_due_days })}`}
              {p.audience === 'societe' && ` · ${t('tariffs.forCompany', { name: p.company_name })}`}
              {p.status === 'archive' && ` · ${t('pms.archived')}`}
              {p.status === 'actif' && (
                <span role="group" aria-label={t('tariffs.mealsOf', { name: p.name })} className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
                  <span className="text-neutral-600">{t('tariffs.meals')}</span>
                  {MEALS.map((m) => (
                    <label key={m} className="flex items-center gap-1.5">
                      <input type="checkbox" checked={p.meals.includes(m)} disabled={include.isPending}
                        onChange={(e) => include.mutate({ plan: p, meals: MEALS.filter((x) => (x === m ? e.target.checked : p.meals.includes(x))) })} /> {t(`pos.meals.${m}`)}
                    </label>
                  ))}
                </span>
              )}
            </span>
            <span className="flex shrink-0 gap-2">
            <Button onClick={() => {
              const name = window.prompt(t('tariffs.formulaEnglish'), p.translations.en ?? '')
              if (name !== null) translate.mutate({ plan: p, name: name.trim() })
            }}>{t('tariffs.english')}</Button>
            <Button onClick={() => status.mutate(p)}>{t(p.status === 'actif' ? 'pms.archive' : 'pms.reactivate')}</Button>
            </span>
          </li>
        ))}
      </ul>
      <ErrorMessage error={status.error ?? translate.error ?? include.error} />
      <h2 className="font-medium">{t('tariffs.newPlan')}</h2>
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('pms.create')}>
        <Field name="code" label={t('pms.code')} placeholder="BB" required />
        <Field name="name" label={t('pms.name')} placeholder={t('tariffs.planExample')} required />
        <Field name="inclusions" label={t('tariffs.inclusions')} placeholder={t('tariffs.inclusionsExample')} />
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">{t('tariffs.meals')}</legend>
          <div className="flex flex-wrap gap-4">
            {MEALS.map((m) => <label key={m} className="flex items-center gap-2 text-sm"><input type="checkbox" name={`meal_${m}`} /> {t(`pos.meals.${m}`)}</label>)}
          </div>
          <p className="text-sm text-neutral-600">{t('tariffs.mealsHelp')}</p>
        </fieldset>
        <Field name="name_en" label={t('tariffs.formulaEnglish')} placeholder="Bed and breakfast" maxLength={200} />
        <Field name="discount_percent" type="number" min="0" max="99" step="0.01" label={t('tariffs.discountPercent')} />
        <Field name="cancellation_hours" type="number" min="0" defaultValue="24" label={t('tariffs.cancellationHours')} />
        <Select name="penalty_kind" label={t('tariffs.penaltyKind')} defaultValue="nuits">
          {['aucune', 'nuits', 'pourcentage'].map((k) => <option key={k} value={k}>{t(`tariffs.penaltyKinds.${k}`)}</option>)}
        </Select>
        <Field name="penalty_value" type="number" min="0" step="0.01" defaultValue="1" label={t('tariffs.penaltyValue')} />
        <Select name="deposit_kind" label={t('tariffs.depositKind')} defaultValue="aucun">
          {['aucun', 'montant', 'pourcentage'].map((k) => <option key={k} value={k}>{t(`tariffs.depositKinds.${k}`)}</option>)}
        </Select>
        <Field name="deposit_value" type="number" min="0" step="0.01" label={t('tariffs.depositValue')} />
        <Field name="deposit_due_days" type="number" min="0" label={t('tariffs.depositDueDays')} />
      </Form>
    </section>
  )
}

function Seasons() {
  const { t } = useTranslation()
  const list = useHereQuery<Season[]>('pms/seasons')
  const save = useOrgMutation<Season, Record<string, string>>((v) => ({
    path: 'pms/seasons', here: true,
    body: { name: v.name, periods: [{ start_date: v.start_date, end_date: v.end_date }] },
  }))
  return (
    <section className="space-y-3">
      <p className="text-sm text-neutral-600">{t('tariffs.seasonsIntro')}</p>
      <ul className="text-sm">
        {list.data?.map((s) => (
          <li key={s.id}><strong>{s.name}</strong> · {s.periods.map((p) => t('pms.fromTo', { from: p.start_date, to: p.end_date })).join(' ; ')}</li>
        ))}
      </ul>
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('pms.create')}>
        <Field name="name" label={t('pms.name')} placeholder={t('tariffs.seasonExample')} required />
        <Field name="start_date" type="date" label={t('pms.start')} required />
        <Field name="end_date" type="date" label={t('tariffs.endIncluded')} required />
      </Form>
    </section>
  )
}

function Grid() {
  const { t } = useTranslation()
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const seasons = useHereQuery<Season[]>('pms/seasons')
  const list = useHereQuery<Rate[]>('pms/rates?current=1')
  const [today] = useState(() => new Date().toISOString().slice(0, 10))
  const set = useOrgMutation<Rate, Record<string, string>>((v) => ({
    path: 'pms/rates', here: true,
    body: {
      plan_id: v.plan_id, room_type_id: v.room_type_id, price: v.price, valid_from: v.valid_from,
      season_id: v.season_id || null, weekday: v.weekday === '' ? null : Number(v.weekday),
    },
  }))
  const close = useOrgMutation<Rate, { id: string; valid_to: string }>(({ id, valid_to }) => ({
    path: `pms/rates/${id}/close`, here: true, body: { valid_to },
  }))
  return (
    <section className="space-y-3">
      <p className="text-sm text-neutral-600">{t('tariffs.gridIntro')}</p>
      {list.data?.length === 0 && <p>{t('tariffs.noRate')}</p>}
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left">
            <th>{t('tariffs.plan')}</th><th>{t('pms.type')}</th><th>{t('tariffs.season')}</th><th>{t('tariffs.weekday')}</th>
            <th>{t('tariffs.price')}</th><th>{t('tariffs.validity')}</th><th />
          </tr>
        </thead>
        <tbody>
          {list.data?.map((r) => (
            <tr key={r.id} className="border-t">
              <td>{r.plan_code}</td><td>{r.room_type_code}</td><td>{r.season_name || t('tariffs.base')}</td>
              <td>{r.weekday === null || r.weekday === undefined ? t('tariffs.everyDay') : t(`tariffs.days.${r.weekday}`)}</td>
              <td>{Number(r.price).toFixed(2)}</td>
              <td>{t('pms.fromTo', { from: r.valid_from, to: r.valid_to ?? '…' })}</td>
              <td>
                {!r.valid_to && (
                  <button type="button" className="underline" onClick={() => {
                    const date = window.prompt(t('tariffs.closeOn'), today)
                    if (date) close.mutate({ id: r.id, valid_to: date })
                  }}>{t('tariffs.close')}</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <ErrorMessage error={close.error} />
      <h2 className="font-medium">{t('tariffs.newPrice')}</h2>
      <Form onSubmit={set.mutate} pending={set.isPending} error={set.error} submit={t('tariffs.setPrice')}>
        <Select name="plan_id" label={t('tariffs.plan')}>{plans.data?.map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</Select>
        <Select name="room_type_id" label={t('pms.type')}>{types.data?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}</Select>
        <Select name="season_id" label={t('tariffs.season')}>
          <option value="">{t('tariffs.base')}</option>
          {seasons.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
        <Select name="weekday" label={t('tariffs.weekday')}>
          <option value="">{t('tariffs.everyDay')}</option>
          {WEEKDAYS.map((d) => <option key={d} value={d}>{t(`tariffs.days.${d}`)}</option>)}
        </Select>
        <Field name="price" type="number" min="0" step="0.01" label={t('tariffs.pricePerNight')} required />
        <Field name="valid_from" type="date" min={today} defaultValue={today} label={t('pms.effectiveFrom')} required />
      </Form>
    </section>
  )
}

function Supplements() {
  const { t } = useTranslation()
  const list = useHereQuery<Supplement[]>('pms/supplements')
  const save = useOrgMutation<Supplement, Record<string, string>>((v) => ({
    path: 'pms/supplements', here: true,
    body: {
      kind: v.kind, price: v.price,
      age_bands: v.kind === 'enfant' && v.free_until
        ? [{ up_to_age: Number(v.free_until), percent: '0' }, ...(v.half_until ? [{ up_to_age: Number(v.half_until), percent: '50' }] : [])]
        : [],
    },
  }))
  return (
    <section className="space-y-3">
      <p className="text-sm text-neutral-600">{t('tariffs.supplementsIntro')}</p>
      <ul className="text-sm">
        {list.data?.map((s) => (
          <li key={s.id}>
            <strong>{t(`tariffs.kinds.${s.kind}`)}</strong>{s.room_type_code && ` (${s.room_type_code})`} · {Number(s.price).toFixed(2)}
            {s.age_bands.map((b) => ` · ${t('tariffs.band', { age: b.up_to_age, percent: Number(b.percent) })}`).join('')}
          </li>
        ))}
      </ul>
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
        <Select name="kind" label={t('tariffs.supplementKind')}>
          {['adulte', 'enfant', 'lit'].map((k) => <option key={k} value={k}>{t(`tariffs.kinds.${k}`)}</option>)}
        </Select>
        <Field name="price" type="number" min="0" step="0.01" label={t('tariffs.pricePerNight')} required />
        <Field name="free_until" type="number" min="0" max="17" label={t('tariffs.freeUntil')} />
        <Field name="half_until" type="number" min="0" max="17" label={t('tariffs.halfUntil')} />
      </Form>
    </section>
  )
}

function Restrictions() {
  const { t } = useTranslation()
  const list = useHereQuery<Restriction[]>('pms/restrictions')
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const add = useOrgMutation<Restriction, Record<string, string>>((v) => ({
    path: 'pms/restrictions', here: true,
    body: {
      plan_id: v.plan_id || null, room_type_id: v.room_type_id || null,
      start_date: v.start_date, end_date: v.end_date,
      min_stay: v.min_stay ? Number(v.min_stay) : null,
      closed_to_arrival: v.closed_to_arrival === 'on', closed_to_departure: v.closed_to_departure === 'on',
      note: v.note ?? '',
    },
  }))
  const remove = useOrgMutation<void, string>((id) => ({ path: `pms/restrictions/${id}`, method: 'DELETE', here: true }))
  return (
    <section className="space-y-3">
      <ul className="text-sm">
        {list.data?.map((r) => (
          <li key={r.id}>
            {t('pms.fromTo', { from: r.start_date, to: r.end_date })} · {r.plan_code || t('tariffs.allPlans')} · {r.room_type_code || t('tariffs.allTypes')}
            {r.min_stay && ` · ${t('tariffs.minStay', { count: r.min_stay })}`}
            {r.closed_to_arrival && ` · ${t('tariffs.cta')}`}{r.closed_to_departure && ` · ${t('tariffs.ctd')}`}
            {r.note && ` · ${r.note}`} · <button type="button" className="underline" onClick={() => remove.mutate(r.id)}>{t('tariffs.remove')}</button>
          </li>
        ))}
      </ul>
      <ErrorMessage error={remove.error} />
      <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('pms.create')}>
        <Select name="plan_id" label={t('tariffs.plan')}><option value="">{t('tariffs.allPlans')}</option>{plans.data?.map((p) => <option key={p.id} value={p.id}>{p.code}</option>)}</Select>
        <Select name="room_type_id" label={t('pms.type')}><option value="">{t('tariffs.allTypes')}</option>{types.data?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code}</option>)}</Select>
        <Field name="start_date" type="date" label={t('pms.start')} required />
        <Field name="end_date" type="date" label={t('tariffs.endIncluded')} required />
        <Field name="min_stay" type="number" min="1" label={t('tariffs.minStayLabel')} />
        <label className="flex gap-2"><input type="checkbox" name="closed_to_arrival" /> {t('tariffs.cta')}</label>
        <label className="flex gap-2"><input type="checkbox" name="closed_to_departure" /> {t('tariffs.ctd')}</label>
        <Field name="note" label={t('pms.reason')} />
      </Form>
    </section>
  )
}

function Sources() {
  const { t } = useTranslation()
  const list = useHereQuery<Source[]>('pms/sources')
  const add = useOrgMutation<Source, Record<string, string>>((v) => ({ path: 'pms/sources', here: true, body: { code: v.code, name: v.name, category: v.category } }))
  const toggle = useOrgMutation<Source, Source>((s) => ({ path: `pms/sources/${s.id}`, method: 'PATCH', here: true, body: { active: !s.active } }))
  return (
    <section className="space-y-3">
      <ul className="divide-y text-sm">
        {list.data?.map((s) => (
          <li key={s.id} className="flex items-center justify-between py-1">
            <span><strong>{s.code}</strong> · {s.name} · {t(`tariffs.categories.${s.category}`)}{!s.active && ` · ${t('paymentMethods.inactive')}`}</span>
            <Button onClick={() => toggle.mutate(s)}>{t(s.active ? 'paymentMethods.disable' : 'paymentMethods.enable')}</Button>
          </li>
        ))}
      </ul>
      <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('pms.create')}>
        <Field name="code" label={t('pms.code')} required />
        <Field name="name" label={t('pms.name')} required />
        <Select name="category" label={t('tariffs.category')}>
          {['direct', 'agence', 'societe', 'plateforme'].map((c) => <option key={c} value={c}>{t(`tariffs.categories.${c}`)}</option>)}
        </Select>
      </Form>
    </section>
  )
}

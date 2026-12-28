import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { duration } from '@/features/maintenance/model'
import { Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { TIP_METHODS, TIP_TONES, isoToday, typedNumber, type TipDesk, type TipPending, type TipPool } from './model'
import { HrPage } from './shared'

const PRICE = '[0-9\\s]+([.,][0-9]{1,2})?'

/** E229 : pourboires encaissés, répartis selon la règle de l'établissement (7.4). */
export function TipsPage() {
  const { t } = useTranslation()
  const found = useHereQuery<TipDesk>('hr/tip-pools')
  const [open, setOpen] = useState('')
  const [form, setForm] = useState<TipPending | 'manual' | null>(null)
  const data = found.data
  const done = (pool: TipPool) => { setForm(null); setOpen(pool.id) }
  return (
    <HrPage title={t('menu.hr.tips')} subtitle={t('hr.tips.help')} loading={found.isPending} error={found.error}>
      {data && (
        <>
          <section className="space-y-4">
            <CardTitle action={<Button onClick={() => setForm(form === 'manual' ? null : 'manual')}>{t(form === 'manual' ? 'common.cancel' : 'hr.tips.enter')}</Button>}>{t('hr.tips.pending')}</CardTitle>
            {form === 'manual' && <ManualForm data={data} onDone={done} />}
            {data.pending.length === 0 && form !== 'manual' && <p>{t('hr.tips.nothingPending')}</p>}
            <ul className="divide-y">
              {data.pending.map((p) => {
                const chosen = form === p
                return (
                  <li key={`${p.outlet_id}${p.currency}`} className="space-y-3 py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p><strong>{p.outlet}</strong> · {amount(p.amount, p.currency)}<br /><span className="text-sm text-neutral-600">{showDates(t('hr.fromTo', { start: p.first, end: p.last }))}</span></p>
                      <Button variant="primary" aria-label={t('hr.tips.computeNamed', { name: `${p.outlet}, ${p.currency}` })} onClick={() => setForm(chosen ? null : p)}>{t(chosen ? 'common.cancel' : 'hr.tips.compute')}</Button>
                    </div>
                    {chosen && <ComputeForm pending={p} onDone={done} />}
                  </li>
                )
              })}
            </ul>
          </section>
          <section className="space-y-4">
            <CardTitle>{t('hr.tips.pools')}</CardTitle>
            {data.pools.length === 0 && <p>{t('hr.tips.noPool')}</p>}
            <ul className="divide-y">
              {data.pools.map((p) => {
                const name = showDates(`${p.outlet}, ${p.starts_on}`)
                return (
                  <li key={p.id} className="space-y-3 py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p><strong>{p.outlet}</strong> · {amount(p.amount, p.currency)} <Badge tone={TIP_TONES[p.status]}>{t(`hr.tips.statuses.${p.status}`)}</Badge><br /><span className="text-sm text-neutral-600">{showDates(t('hr.fromTo', { start: p.starts_on, end: p.ends_on }))}</span></p>
                      <Button aria-label={t('hr.tips.openNamed', { name })} onClick={() => setOpen(open === p.id ? '' : p.id)}>{t(open === p.id ? 'common.close' : 'hr.tips.open')}</Button>
                    </div>
                    {open === p.id && <Pool id={p.id} onGone={() => setOpen('')} />}
                  </li>
                )
              })}
            </ul>
          </section>
          <Rules data={data} />
        </>
      )}
    </HrPage>
  )
}

const usePool = (onDone: (pool: TipPool) => void) => useOrgMutation<TipPool, Record<string, unknown>>((body) => ({ path: 'hr/tip-pools', here: true, body }), onDone)

function ComputeForm({ pending, onDone }: { pending: TipPending; onDone: (pool: TipPool) => void }) {
  const { t } = useTranslation()
  const save = usePool(onDone)
  return (
    <form className="card form-grid" onSubmit={(e) => {
      e.preventDefault()
      const v = Object.fromEntries(new FormData(e.currentTarget))
      save.mutate({ outlet_id: pending.outlet_id, currency: pending.currency, starts_on: v.starts_on, ends_on: v.ends_on })
    }}>
      <Field name="starts_on" type="date" label={t('hr.tips.from')} defaultValue={pending.first} required />
      <Field name="ends_on" type="date" label={t('hr.tips.to')} defaultValue={pending.last} required />
      <div className="col-span-full space-y-3">
        <ErrorMessage error={save.error} />
        <Button type="submit" variant="primary" disabled={save.isPending}>{t('hr.tips.computeNow')}</Button>
      </div>
    </form>
  )
}

/** Sans le module Restaurant : les pourboires s'écrivent, jour par jour. */
function ManualForm({ data, onDone }: { data: TipDesk; onDone: (pool: TipPool) => void }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState([{ key: 0, day: '', employee_id: '', amount: '' }])
  const save = usePool(onDone)
  const set = (key: number, part: Partial<(typeof rows)[number]>) => setRows(rows.map((r) => (r.key === key ? { ...r, ...part } : r)))
  return (
    <form className="card space-y-4" onSubmit={(e) => {
      e.preventDefault()
      const v = Object.fromEntries(new FormData(e.currentTarget))
      save.mutate({ label: v.label, currency: v.currency, starts_on: v.starts_on, ends_on: v.ends_on, lines: rows.map((r) => ({ day: r.day, employee_id: r.employee_id || null, amount: typedNumber(r.amount) })) })
    }}>
      <p className="text-sm text-neutral-600">{t('hr.tips.enterHelp')}</p>
      <div className="form-grid">
        <Field name="label" label={t('hr.tips.label')} maxLength={100} required />
        <Select name="currency" label={t('hr.trainings.currency')} defaultValue="" required>
          <option value="" disabled>{t('hr.choose')}</option>
          {data.options.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
        </Select>
        <Field name="starts_on" type="date" label={t('hr.tips.from')} max={isoToday()} required />
        <Field name="ends_on" type="date" label={t('hr.tips.to')} max={isoToday()} required />
      </div>
      {rows.map((r, i) => {
        const named = (key: string) => t('hr.tips.lineField', { field: t(key), rank: i + 1 })
        return (
          <div key={r.key} className="flex flex-wrap items-end gap-3">
            <Field type="date" label={named('hr.planning.day')} value={r.day} required onChange={(e) => set(r.key, { day: e.target.value })} />
            <Field inputMode="decimal" pattern={PRICE} label={named('hr.tips.amount')} value={r.amount} required onChange={(e) => set(r.key, { amount: e.target.value })} />
            <Select label={named('hr.tips.receivedBy')} value={r.employee_id} onChange={(e) => set(r.key, { employee_id: e.target.value })}>
              <option value="">{t('hr.tips.wholeTeam')}</option>
              {data.options.people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            {rows.length > 1 && <Button aria-label={named('hr.planning.removeNeed')} onClick={() => setRows(rows.filter((x) => x !== r))}>{t('hr.planning.removeNeed')}</Button>}
          </div>
        )
      })}
      <Button onClick={() => setRows([...rows, { key: Math.max(...rows.map((r) => r.key)) + 1, day: rows.at(-1)?.day ?? '', employee_id: '', amount: '' }])}>{t('hr.tips.addLine')}</Button>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('hr.tips.computeNow')}</Button>
    </form>
  )
}

function Pool({ id, onGone }: { id: string; onGone: () => void }) {
  const { t } = useTranslation()
  const [sure, setSure] = useState(false)
  const found = useHereQuery<TipPool>(`hr/tip-pools/${id}`)
  const pool = found.data
  const act = useOrgMutation<TipPool, 'compute' | 'distribute'>((verb) => ({ path: `hr/tip-pools/${id}/${verb}`, here: true, body: { version: pool?.version } }), () => setSure(false))
  const drop = useOrgMutation<void>(() => ({ path: `hr/tip-pools/${id}?version=${pool?.version}`, method: 'DELETE', here: true }), onGone)
  if (!pool) return found.isPending ? <Loading /> : <ErrorMessage error={found.error} />
  const computed = pool.status === 'calculee'
  const timed = pool.shares.some((s) => s.minutes > 0)
  const weighted = pool.methods.includes('heures_ponderees')
  const busy = act.isPending || drop.isPending
  return (
    <div className="card space-y-4">
      <p>{pool.methods.map((m) => t(`hr.tips.methods.${m}`)).join(' · ')}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-neutral-600"><th scope="col" className="p-2">{t('hr.employee')}</th>{timed && <th scope="col" className="p-2 text-right">{t('hr.tips.hours')}</th>}{weighted && <th scope="col" className="p-2 text-right">{t('hr.tips.parts')}</th>}<th scope="col" className="p-2 text-right">{t('hr.tips.amount')}</th></tr></thead>
          <tbody className="divide-y">
            {pool.shares.map((s, i) => (
              <tr key={i}><th scope="row" className="p-2 text-left font-normal">{s.employee}</th>{timed && <td className="p-2 text-right tabular-nums">{duration(s.minutes)}</td>}{weighted && <td className="p-2 text-right tabular-nums">{Number(s.parts).toLocaleString('fr-FR')}</td>}<td className="p-2 text-right tabular-nums">{amount(s.amount, pool.currency)}</td></tr>
            ))}
            <tr className="font-semibold"><th scope="row" className="p-2 text-left">{t('hr.tips.total')}</th>{timed && <td />}{weighted && <td />}<td className="p-2 text-right tabular-nums">{amount(pool.amount, pool.currency)}</td></tr>
          </tbody>
        </table>
      </div>
      <details>
        <summary className="min-h-11 cursor-pointer font-semibold">{t(pool.manual ? 'hr.tips.typed' : 'hr.tips.collected', { count: pool.lines.length })}</summary>
        <ul className="divide-y text-sm">
          {pool.lines.map((l, i) => <li key={i} className="flex justify-between gap-2 py-2"><span>{showDates(l.day)}{l.server && ` · ${l.server}`}{Number(l.amount) < 0 && ` · ${t('hr.tips.takenBack')}`}</span><span className="tabular-nums">{amount(l.amount, pool.currency)}</span></li>)}
        </ul>
      </details>
      <p className="text-sm text-neutral-600">{t('hr.tips.computedBy', { name: pool.created_by })}{pool.distributed_at && ` ${t('hr.tips.confirmedBy', { name: pool.distributed_by, date: new Date(pool.distributed_at).toLocaleDateString('fr-FR') })}`}</p>
      {computed && pool.waiting > 0 && <p className="font-semibold">{t('hr.tips.waiting', { count: pool.waiting })}</p>}
      {computed && pool.mine && <p className="font-semibold">{t('hr.tips.mine')}</p>}
      <ErrorMessage error={act.error ?? drop.error} />
      {sure && (
        <div className="flex flex-wrap items-center gap-3 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{t('hr.tips.confirmHelp')}</p>
          <Button variant="primary" disabled={busy} onClick={() => act.mutate('distribute')}>{t('hr.tips.confirm')}</Button>
          <Button onClick={() => setSure(false)}>{t('common.cancel')}</Button>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {computed && !sure && <Button variant="primary" disabled={busy || pool.waiting > 0 || pool.mine} onClick={() => setSure(true)}>{t('hr.tips.distribute')}</Button>}
        {computed && <Button disabled={busy} onClick={() => act.mutate('compute')}>{t('hr.tips.recompute')}</Button>}
        <DownloadButton path={`hr/tip-pools/${id}/document`} label={t('hr.tips.document')} />
        {computed && <Button disabled={busy} onClick={() => drop.mutate(undefined)}>{t('hr.tips.discard')}</Button>}
      </div>
    </div>
  )
}

/** Règles datées : un changement vaut pour les jours qui suivent, jamais pour le passé (RG-POU-03). */
function Rules({ data }: { data: TipDesk }) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const drop = useOrgMutation<void, string>((id) => ({ path: `hr/tip-rules/${id}`, method: 'DELETE', here: true }))
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'hr.tips.newRule')}</Button>}>{t('hr.tips.rules')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.tips.rulesHelp')}</p>
      {adding && <RuleForm data={data} onDone={() => setAdding(false)} />}
      <ErrorMessage error={drop.error} />
      {data.rules.length === 0 && !adding && <p>{t('hr.tips.noRule')}</p>}
      <ul className="divide-y">
        {data.rules.map((r) => {
          const place = r.outlet || t('hr.tips.manualRule')
          return (
            <li key={r.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
              <div>
                <p><strong>{place}</strong> · {t(`hr.tips.methods.${r.method}`)}</p>
                <p className="text-sm text-neutral-600">{showDates(t('hr.since', { start: r.valid_from }))}{r.departments.length > 0 && ` · ${r.departments.join(', ')}`}</p>
                {r.weights.length > 0 && <p className="text-sm">{r.weights.map((w) => `${w.position} × ${Number(w.weight).toLocaleString('fr-FR')}`).join(', ')}</p>}
              </div>
              <Button aria-label={t('hr.staffing.dropNamed', { name: showDates(`${place}, ${r.valid_from}`) })} disabled={drop.isPending} onClick={() => drop.mutate(r.id)}>{t('hr.staffing.drop')}</Button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function RuleForm({ data, onDone }: { data: TipDesk; onDone: () => void }) {
  const { t } = useTranslation()
  const [method, setMethod] = useState<string>('heures')
  const [chosen, setChosen] = useState<string[]>([])
  const [weights, setWeights] = useState<Record<string, string>>({})
  const save = useOrgMutation<void, Record<string, unknown>>((body) => ({ path: 'hr/tip-rules', here: true, body }), onDone)
  const shared = method !== 'individuelle'
  return (
    <form className="card space-y-4" onSubmit={(e) => {
      e.preventDefault()
      const v = Object.fromEntries(new FormData(e.currentTarget))
      save.mutate({
        outlet_id: v.outlet_id || null, method, valid_from: v.valid_from, department_ids: shared ? chosen : [],
        weights: method === 'heures_ponderees' ? Object.entries(weights).filter(([, w]) => w.trim()).map(([position_id, w]) => ({ position_id, weight: typedNumber(w) })) : [],
      })
    }}>
      <div className="form-grid">
        <Select name="outlet_id" label={t('hr.staffing.outlet')} defaultValue={data.options.outlets[0]?.id ?? ''}>
          {data.options.outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          <option value="">{t('hr.tips.manualRule')}</option>
        </Select>
        <Select label={t('hr.tips.method')} value={method} onChange={(e) => setMethod(e.target.value)}>
          {TIP_METHODS.map((m) => <option key={m} value={m}>{t(`hr.tips.methods.${m}`)}</option>)}
        </Select>
        <Field name="valid_from" type="date" label={t('hr.tips.validFrom')} required />
      </div>
      {shared && (
        <fieldset className="space-y-2">
          <legend className="font-semibold">{t('hr.tips.who')}</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {data.options.departments.map((d) => <Tick key={d.id} label={d.name} checked={chosen.includes(d.id)} onChange={(on) => setChosen(on ? [...chosen, d.id] : chosen.filter((x) => x !== d.id))} />)}
          </div>
        </fieldset>
      )}
      {method === 'heures_ponderees' && (
        <fieldset className="space-y-2">
          <legend className="font-semibold">{t('hr.tips.weights')}</legend>
          <p className="text-sm text-neutral-600">{t('hr.tips.weightsHelp')}</p>
          <div className="form-grid">
            {data.options.positions.map((p) => <Field key={p.id} inputMode="decimal" pattern={PRICE} label={p.name} value={weights[p.id] ?? ''} onChange={(e) => setWeights({ ...weights, [p.id]: e.target.value })} />)}
          </div>
        </fieldset>
      )}
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('hr.save')}</Button>
    </form>
  )
}

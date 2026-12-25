import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { ORDER_TONES, PRIORITIES, duration, moment, monthName, type ForeseenOrder, type Plan, type PlanLoad, type PlanOptions, type PlanRow } from './model'
import { Area, ChoiceField, Tick } from './shared'

const SCOPES = ['equipement', 'famille', 'lieu'] as const
const UNITS = ['jour', 'semaine', 'mois'] as const
const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1)

/** E186 : plans d'entretien et charge des semaines à venir. */
export function PlansPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('view') === 'charge' ? 'charge' : 'plans'
  const run = useOrgMutation<{ created: number }>(() => ({ path: 'maintenance/plans/run', here: true, body: {} }))
  const title = t('menu.maintenance.plans')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={t('maintenance.plans.help')}
      actions={(
        <>
          <Button disabled={run.isPending} onClick={() => run.mutate(undefined)}>{t('maintenance.plans.run')}</Button>
          <LinkButton variant="primary" to="/plans-entretien/nouveau">{t('maintenance.plans.new')}</LinkButton>
        </>
      )}>
      <ErrorMessage error={run.error} />
      {run.data && <p role="status">{t('maintenance.plans.ran', { count: run.data.created })}</p>}
      <div role="tablist" className="tabs">
        {(['plans', 'charge'] as const).map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={tab === name} onClick={() => setParams(name === 'charge' ? { view: 'charge' } : {}, { replace: true })}>{t(`maintenance.plans.tabs.${name}`)}</button>)}
      </div>
      {tab === 'charge' ? <Load /> : <List />}
    </AdminPage>
  )
}

function Rhythm({ row }: { row: Pick<PlanRow, 'interval' | 'unit' | 'meter_step'> }) {
  const { t } = useTranslation()
  return <>{[
    row.interval && row.unit && t(`maintenance.plans.every.${row.unit}`, { count: row.interval }),
    row.meter_step && t('maintenance.plans.everyMeter', { step: Number(row.meter_step).toLocaleString('fr-FR') }),
  ].filter(Boolean).join(t('maintenance.plans.or'))}</>
}

function List() {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(false)
  const list = useHereQuery<PlanRow[]>(`maintenance/plans${archived ? '?archived=1' : ''}`)
  if (!list.data) return list.error ? <ErrorMessage error={list.error} /> : <Loading />
  return (
    <>
      <Tick label={t('maintenance.plans.showStopped')} checked={archived} onChange={setArchived} />
      {list.data.length === 0 && <p>{t('maintenance.plans.none')}</p>}
      <ul className="divide-y">
        {list.data.map((p) => (
          <li key={p.id} className="space-y-1">
            <p className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/plans-entretien/${p.id}`}>{p.name}</Link>
              {p.status === 'archive' && <Badge>{t('maintenance.plans.stopped')}</Badge>}
              {p.late > 0 && <Badge tone="critical">{t('maintenance.plans.late', { count: p.late })}</Badge>}
              {p.status === 'actif' && p.followed === 0 && <Badge tone="warning">{t('maintenance.plans.nothingFollowed')}</Badge>}
            </p>
            <p className="text-sm text-neutral-600">{p.subject} · <Rhythm row={p} /> · {p.assignee || t('maintenance.noAssignee')}</p>
            {p.next_due_on && <p className="text-sm">{t('maintenance.plans.next', { date: showDates(p.next_due_on) })}</p>}
          </li>
        ))}
      </ul>
    </>
  )
}

function Load() {
  const { t } = useTranslation()
  const found = useHereQuery<PlanLoad>('maintenance/plans/load')
  if (!found.data) return found.error ? <ErrorMessage error={found.error} /> : <Loading />
  const { weeks, rows } = found.data
  return (
    <section className="space-y-3">
      <p className="text-sm text-neutral-600">{t('maintenance.plans.loadHelp')}</p>
      {rows.length === 0 ? <p>{t('maintenance.plans.noLoad')}</p> : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[48rem]">
            <thead><tr><th scope="col" className="p-2 text-left">{t('maintenance.assignee')}</th>{weeks.map((w) => <th key={w} scope="col" className="p-2 text-right text-sm">{t('maintenance.plans.weekOf', { date: showDates(w) })}</th>)}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.assignee_kind}:${r.name}`} className="border-t border-neutral-200">
                  <th scope="row" className="p-2 text-left">{r.name || t('maintenance.noAssignee')}</th>
                  {weeks.map((w, i) => <td key={w} className="p-2 text-right tabular-nums">{r.orders[i] === 0 ? '—' : <>{r.minutes[i] > 0 && <span className="block">{duration(r.minutes[i])}</span>}<span className="block text-sm text-neutral-600">{t('maintenance.plans.jobs', { count: r.orders[i] })}</span></>}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** Ordre ouvert d'un passage ou d'un contrôle. */
export function OpenOrder({ order }: { order: ForeseenOrder }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {canHere('work_order.view') ? <Link className="underline" to={`/ordres-de-travail/${order.id}`}>{order.number}</Link> : order.number}
      <Badge tone={ORDER_TONES[order.status]}>{t(`maintenance.orderStatuses.${order.status}`)}</Badge>
      {order.missed > 0 && <Badge tone="critical">{t('maintenance.plans.missed', { count: order.missed })}</Badge>}
    </span>
  )
}

export function NewPlanPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId } = useOrganisation()
  const save = useOrgMutation<Plan, Record<string, unknown>>((body) => ({ path: 'maintenance/plans', here: true, body }), (plan) => navigate(`/plans-entretien/${plan.id}`))
  const title = t('maintenance.plans.new')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage title={title} back="/plans-entretien"><PlanForm pending={save.isPending} error={save.error} submit={t('maintenance.create')} onSubmit={save.mutate} /></AdminPage>
}

export function PlanPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Plan>(`maintenance/plans/${id}`)
  return (
    <AdminPage title={found.data?.name ?? t('menu.maintenance.plans')} back="/plans-entretien" loading={found.isPending} error={found.error}>
      {found.data && <Sheet plan={found.data} />}
    </AdminPage>
  )
}

function Sheet({ plan }: { plan: Plan }) {
  const { t } = useTranslation()
  const [panel, setPanel] = useState<'' | 'edit' | 'skip'>('')
  const act = useOrgMutation<Plan, { action: string; method?: string; body: Record<string, unknown> }>(({ action, method, body }) => ({ path: `maintenance/plans/${plan.id}${action}`, here: true, method, body: { version: plan.version, ...body } }), () => setPanel(''))
  const active = plan.status === 'actif'
  const toggle = (name: 'edit' | 'skip') => { act.reset(); setPanel(panel === name ? '' : name) }
  const facts = [
    [t('maintenance.plans.followed'), plan.subject],
    [t('maintenance.plans.anchor'), plan.interval && t(`maintenance.plans.anchors.${plan.anchor}`)],
    [t('maintenance.plans.avoided'), plan.avoided_months.map(monthName).join(', ')],
    [t('maintenance.assignee'), plan.assignee || t('maintenance.noAssignee')],
    [t('maintenance.priority'), t(`maintenance.priorities.${plan.priority}`)],
    [t('maintenance.plans.expected'), plan.expected_minutes && duration(plan.expected_minutes)],
    [t('maintenance.plans.parts'), plan.parts],
    [t('maintenance.safety'), plan.safety],
  ].filter((f): f is [string, string] => !!f[1])
  return (
    <>
      <section className="space-y-3">
        <p className="text-lg"><Rhythm row={plan} /></p>
        {!active && <p><Badge>{t('maintenance.plans.stopped')}</Badge> {t('maintenance.plans.stoppedHelp')}</p>}
        <div className="flex flex-wrap gap-2">
          {active && <Button onClick={() => toggle('edit')}>{t('maintenance.edit')}</Button>}
          {active && plan.targets.length > 0 && <Button onClick={() => toggle('skip')}>{t('maintenance.plans.skip')}</Button>}
          <Button disabled={act.isPending} onClick={() => act.mutate({ action: '/archive', body: { archived: active } })}>{t(active ? 'maintenance.plans.stop' : 'maintenance.plans.restart')}</Button>
        </div>
        <ErrorMessage error={act.error} />
      </section>
      {panel === 'edit' && <PlanForm plan={plan} pending={act.isPending} error={null} submit={t('maintenance.save')} onCancel={() => setPanel('')} onSubmit={(body) => act.mutate({ action: '', method: 'PUT', body })} />}
      {panel === 'skip' && <Skip plan={plan} pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/skip', body })} />}
      <dl className="grid gap-4 sm:grid-cols-3">{facts.map(([k, v]) => <div key={k}><dt className="text-sm text-neutral-600">{k}</dt><dd className="whitespace-pre-line">{v}</dd></div>)}</dl>
      {plan.tasks.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.checklistTitle')}</CardTitle>
          <ol className="list-decimal space-y-1 pl-5">{plan.tasks.map((x, i) => <li key={i}>{x.label} {x.needs_photo && <Badge tone="info">{t('maintenance.photoNeeded')}</Badge>}</li>)}</ol>
        </section>
      )}
      <section>
        <CardTitle>{t('maintenance.plans.passages')}</CardTitle>
        {plan.targets.length === 0 && <p>{t('maintenance.plans.nothingFollowed')}</p>}
        <ul className="divide-y">
          {plan.targets.map((x) => (
            <li key={x.id} className="space-y-1">
              <p><strong>{x.name}</strong> <span className="text-sm text-neutral-600">{x.location}</span></p>
              <p className="text-sm">
                {[
                  x.next_due_on && t('maintenance.plans.next', { date: showDates(x.next_due_on) }),
                  plan.meter_step && (x.meter_used === null ? t('maintenance.plans.noReading') : t('maintenance.plans.meterUsed', { used: Number(x.meter_used).toLocaleString('fr-FR'), step: Number(plan.meter_step).toLocaleString('fr-FR') })),
                ].filter(Boolean).join(' · ')}
              </p>
              {x.order && <p className="text-sm">{t('maintenance.plans.current')} <OpenOrder order={x.order} /></p>}
            </li>
          ))}
        </ul>
      </section>
      {plan.skips.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.plans.skipped')}</CardTitle>
          <ul className="space-y-1 text-sm">{plan.skips.map((x) => <li key={`${x.at}${x.name}`}>{[moment(x.at), x.name, x.due_on && t('maintenance.plans.dueOn', { date: showDates(x.due_on) }), x.reason, x.by].filter(Boolean).join(' · ')}</li>)}</ul>
        </section>
      )}
    </>
  )
}

function Skip({ plan, pending, onSubmit }: { plan: Plan; pending: boolean; onSubmit: (body: Record<string, unknown>) => void }) {
  const { t } = useTranslation()
  return (
    <Form pending={pending} error={null} submit={t('maintenance.plans.skip')} onSubmit={(v) => onSubmit({ reason: v.reason, ...(v.target ? { target_ids: [v.target] } : {}) })}>
      <p className="text-sm text-neutral-600">{t('maintenance.plans.skipHelp')}</p>
      {plan.targets.length > 1 && (
        <Select name="target" label={t('maintenance.plans.skipWhat')}>
          <option value="">{t('maintenance.plans.skipAll', { count: plan.targets.length })}</option>
          {plan.targets.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
      )}
      <Field name="reason" label={t('maintenance.plans.skipReason')} maxLength={300} required />
    </Form>
  )
}

type Step = { key: number; label: string; needs_photo: boolean }

function PlanForm({ plan, pending, error, submit, onSubmit, onCancel }: { plan?: Plan; pending: boolean; error: unknown; submit: string; onSubmit: (body: Record<string, unknown>) => void; onCancel?: () => void }) {
  const { t } = useTranslation()
  const options = useHereQuery<PlanOptions>('maintenance/plans/options')
  const [scope, setScope] = useState<string>(plan?.scope ?? 'equipement')
  const [item, setItem] = useState(plan?.equipment_id ?? '')
  const [place, setPlace] = useState(plan?.location_id ?? '')
  const [byDate, setByDate] = useState(plan ? plan.interval !== null : true)
  const [byMeter, setByMeter] = useState(plan ? plan.meter_step !== null : false)
  const [avoided, setAvoided] = useState(new Set(plan?.avoided_months))
  const [who, setWho] = useState(
    plan?.user_id ? `technicien:${plan.user_id}` : plan?.team_id ? `equipe:${plan.team_id}` : plan?.contract_id ? `contrat:${plan.contract_id}` : plan?.assignee_kind === 'prestataire' ? `prestataire:${plan.provider_id ?? ''}` : '',
  )
  const [steps, setSteps] = useState<Step[]>(() => (plan?.tasks ?? []).map((x, key) => ({ key, label: x.label, needs_photo: x.needs_photo ?? false })))
  if (!options.data) return options.error ? <ErrorMessage error={options.error} /> : <Loading />
  const { equipment, families, locations, technicians, teams, suppliers, contracts } = options.data
  const [kind, id] = who.split(':')
  const change = (key: number, values: Partial<Step>) => setSteps(steps.map((s) => (s.key === key ? { ...s, ...values } : s)))
  return (
    <form className="card max-w-3xl space-y-5" onSubmit={(e) => {
      e.preventDefault()
      const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
      onSubmit({
        name: v.name, scope,
        equipment_id: scope === 'equipement' ? item || null : null,
        family_id: scope === 'famille' ? v.family_id : null,
        location_id: scope === 'equipement' ? null : place || null,
        interval: byDate ? Number(v.interval) : null,
        unit: byDate ? v.unit : '',
        starts_on: byDate ? v.starts_on : null,
        anchor: v.anchor ?? 'prevue',
        meter_step: byMeter && scope !== 'lieu' ? v.meter_step.replace(',', '.') : null,
        lead_days: v.lead_days === '' ? null : Number(v.lead_days),
        avoided_months: byDate ? [...avoided] : [],
        priority: v.priority,
        expected_minutes: v.expected_minutes === '' ? null : Number(v.expected_minutes),
        parts: v.parts, safety: v.safety,
        assignee_kind: kind === 'contrat' ? 'prestataire' : kind,
        user_id: kind === 'technicien' ? id : null,
        team_id: kind === 'equipe' ? id : null,
        contract_id: kind === 'contrat' ? id : null,
        provider_id: kind === 'prestataire' ? id || null : null,
        provider_name: v.provider_name ?? '',
        tasks: steps.filter((s) => s.label.trim()).map(({ label, needs_photo }) => ({ label, needs_photo })),
      })
    }}>
      <Field name="name" label={t('maintenance.plans.name')} defaultValue={plan?.name} maxLength={120} required />
      <Select label={t('maintenance.plans.scope')} value={scope} onChange={(e) => setScope(e.target.value)}>{SCOPES.map((s) => <option key={s} value={s}>{t(`maintenance.plans.scopes.${s}`)}</option>)}</Select>
      {scope === 'equipement' && <ChoiceField label={t('maintenance.equipmentName')} value={item} onChange={setItem} required choices={equipment.map((x) => ({ id: x.id, label: `${x.name} (${x.code})` }))} />}
      {scope === 'famille' && <Select name="family_id" label={t('maintenance.family')} defaultValue={plan?.family_id ?? ''} required><option value="">{t('maintenance.choose')}</option>{families.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</Select>}
      {scope !== 'equipement' && <ChoiceField label={t(scope === 'famille' ? 'maintenance.plans.onlyIn' : 'maintenance.place')} value={place} onChange={setPlace} required={scope === 'lieu'} choices={locations.map((l) => ({ id: l.id, label: l.path }))} />}
      <fieldset className="space-y-3">
        <legend className="font-semibold">{t('maintenance.plans.rhythm')}</legend>
        {byDate && byMeter && scope !== 'lieu' && <p className="text-sm text-neutral-600">{t('maintenance.plans.firstWins')}</p>}
        <Tick label={t('maintenance.plans.byDate')} checked={byDate} onChange={setByDate} />
        {byDate && (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <Field name="interval" type="number" min={1} max={1000} label={t('maintenance.plans.interval')} defaultValue={plan?.interval ?? 3} required />
              <Select name="unit" label={t('maintenance.plans.unit')} defaultValue={plan?.unit || 'mois'}>{UNITS.map((u) => <option key={u} value={u}>{t(`maintenance.plans.units.${u}`)}</option>)}</Select>
              <Field name="starts_on" type="date" label={t('maintenance.plans.startsOn')} defaultValue={plan?.starts_on ?? ''} required />
            </div>
            <Select name="anchor" label={t('maintenance.plans.anchor')} defaultValue={plan?.anchor ?? 'prevue'}>{(['prevue', 'realisation'] as const).map((a) => <option key={a} value={a}>{t(`maintenance.plans.anchors.${a}`)}</option>)}</Select>
            <fieldset>
              <legend className="text-sm font-medium">{t('maintenance.plans.avoided')}</legend>
              <div className="grid grid-cols-2 sm:grid-cols-4">
                {MONTHS.map((m) => <Tick key={m} label={monthName(m)} checked={avoided.has(m)} onChange={(on) => { const next = new Set(avoided); if (on) next.add(m); else next.delete(m); setAvoided(next) }} />)}
              </div>
            </fieldset>
          </>
        )}
        {scope !== 'lieu' && <Tick label={t('maintenance.plans.byMeter')} checked={byMeter} onChange={setByMeter} />}
        {scope !== 'lieu' && byMeter && <Field name="meter_step" inputMode="decimal" label={t('maintenance.plans.meterStep')} defaultValue={plan?.meter_step ? Number(plan.meter_step) : ''} required />}
      </fieldset>
      <fieldset className="space-y-3">
        <legend className="font-semibold">{t('maintenance.plans.work')}</legend>
        <ul className="space-y-3">
          {steps.map((s, i) => (
            <li key={s.key} className="flex flex-wrap items-end gap-3">
              <div className="min-w-0 flex-1"><Field label={t('maintenance.plans.step', { number: i + 1 })} value={s.label} maxLength={200} onChange={(e) => change(s.key, { label: e.target.value })} /></div>
              <Tick label={t('maintenance.photoNeeded')} checked={s.needs_photo} onChange={(on) => change(s.key, { needs_photo: on })} />
              <Button aria-label={t('maintenance.plans.removeStep', { number: i + 1 })} onClick={() => setSteps(steps.filter((x) => x.key !== s.key))}>{t('maintenance.remove')}</Button>
            </li>
          ))}
        </ul>
        <Button onClick={() => setSteps([...steps, { key: Math.max(-1, ...steps.map((s) => s.key)) + 1, label: '', needs_photo: false }])}>{t('maintenance.plans.addStep')}</Button>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field name="expected_minutes" type="number" min={0} label={t('maintenance.plans.expectedMinutes')} defaultValue={plan?.expected_minutes ?? ''} />
          <Select name="priority" label={t('maintenance.priority')} defaultValue={plan?.priority ?? 'normale'}>{PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}</Select>
        </div>
        <Field name="parts" label={t('maintenance.plans.parts')} defaultValue={plan?.parts} maxLength={500} />
        <Area name="safety" label={t('maintenance.safety')} defaultValue={plan?.safety} maxLength={2000} />
      </fieldset>
      <Select label={t('maintenance.assignee')} value={who} onChange={(e) => setWho(e.target.value)}>
        <option value="">{t('maintenance.plans.decideLater')}</option>
        <optgroup label={t('maintenance.technicians')}>{technicians.map((p) => <option key={p.id} value={`technicien:${p.id}`}>{p.name}</option>)}</optgroup>
        {teams.length > 0 && <optgroup label={t('maintenance.teams')}>{teams.map((x) => <option key={x.id} value={`equipe:${x.id}`}>{x.name}</option>)}</optgroup>}
        {contracts.length > 0 && <optgroup label={t('maintenance.contracts.title')}>{contracts.map((c) => <option key={c.id} value={`contrat:${c.id}`}>{c.supplier_name} ({c.name})</option>)}</optgroup>}
        <optgroup label={t('maintenance.providers')}>
          {suppliers.map((s) => <option key={s.id} value={`prestataire:${s.id}`}>{s.name}</option>)}
          <option value="prestataire:">{t('maintenance.otherProvider')}</option>
        </optgroup>
      </Select>
      {who === 'prestataire:' && <Field name="provider_name" label={t('maintenance.providerName')} defaultValue={plan?.provider_id ? '' : plan?.provider_name} maxLength={150} required />}
      <Field name="lead_days" type="number" min={0} max={90} label={t('maintenance.plans.lead')} defaultValue={plan?.lead_days ?? ''} />
      {plan && <p className="text-sm text-neutral-600">{t('maintenance.plans.editHelp')}</p>}
      <ErrorMessage error={error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={pending || (!byDate && !(byMeter && scope !== 'lieu')) || (scope === 'equipement' && !item) || (scope === 'lieu' && !place)}>{submit}</Button>
        {onCancel && <Button onClick={onCancel}>{t('common.cancel')}</Button>}
      </div>
    </form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { openPdf } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { LIVE, ORDER_TONES, REQUEST_TONES, WAITS, addDays, dayOf, duration, moment, monday, photoMissing, type Order, type Planning } from './model'
import { OrderCosts } from './OrderCosts'
import { OrderParts } from './OrderParts'
import { OrderForm } from './OrdersPages'
import { PlaceBadges, RoomSection } from './RoomBlock'
import { Area, FileButton, Picture, PriorityBadge, Tick } from './shared'

type Act = { action: string; method?: string; body?: Record<string, unknown> }
type Panel = '' | 'edit' | 'plan' | 'pause' | 'finish' | 'return' | 'cancel' | 'time'

/** E183 : consignes, temps, photos et compte rendu. Le bouton principal change avec l'état. */
export function OrderPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Order>(`maintenance/work-orders/${id}`)
  return (
    <AdminPage title={found.data?.title ?? t('menu.maintenance.orders')} subtitle={found.data?.number} back="/ordres-de-travail" loading={found.isPending} error={found.error}>
      {found.data && <Sheet order={found.data} />}
    </AdminPage>
  )
}

function Sheet({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [panel, setPanel] = useState<Panel>('')
  const [big, setBig] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  const act = useOrgMutation<Order, Act>(({ action, method, body }) => ({ path: `maintenance/work-orders/${order.id}${action}`, here: true, method, body: body ?? {} }), () => setPanel(''))
  const manager = canHere('work_order.plan')
  const works = canHere('work_order.execute') && (order.mine || manager)
  const live = LIVE.includes(order.status)
  const running = order.status === 'en_cours'
  const done = order.status === 'termine'
  const closes = done && canHere('work_order.close') && (!!order.checked_at || !order.must_check) && !order.needs_report
  const version = { version: order.version }
  const toggle = (name: Panel) => { act.reset(); setPanel(panel === name ? '' : name) }
  // En cours sans que son propre temps coure : on reprend, ou l'on rejoint l'équipe.
  const canStart = works && live && !!order.assignee_kind && !(running && (order.working || !order.mine))
  return (
    <>
      <section className="space-y-3">
        <p className="flex flex-wrap gap-2">
          <Badge tone={ORDER_TONES[order.status]}>{t(`maintenance.orderStatuses.${order.status}`)}</Badge>
          <PriorityBadge priority={order.priority} />
          <Badge>{t(`maintenance.kinds.${order.kind}`)}</Badge>
          <PlaceBadges row={order} />
          {order.late && <Badge tone="critical">{t('maintenance.late')}</Badge>}
        </p>
        <p><strong>{order.location}</strong>{order.equipment && <> · {canHere('equipment.view') ? <Link className="underline" to={`/equipements/${order.equipment.id}`}>{order.equipment.name}</Link> : order.equipment.name} ({order.equipment.code})</>}</p>
        <p>{order.assignee || t('maintenance.noAssignee')}{order.planned_on && ` · ${t('maintenance.plannedOn', { date: showDates(order.planned_on) })}`}</p>
        {(order.plan || order.inspection) && (
          <p className="text-sm">
            {t(order.plan ? 'maintenance.fromPlan' : 'maintenance.fromCheck')}{' '}
            {canHere(order.plan ? 'maintenance_plan.manage' : 'maintenance_contract.view') ? <Link className="underline" to={order.plan ? `/plans-entretien/${order.plan.id}` : '/controles'}>{(order.plan ?? order.inspection)!.name}</Link> : (order.plan ?? order.inspection)!.name}
            {order.due_on && ` · ${t('maintenance.plans.dueOn', { date: showDates(order.due_on) })}`}
            {order.expected_minutes ? ` · ${t('maintenance.plans.expectedShort', { time: duration(order.expected_minutes) })}` : ''}
          </p>
        )}
        {order.missed > 0 && live && <p role="note" className="rounded border border-red-200 bg-red-50 p-3">{t('maintenance.plans.missedLong', { count: order.missed })}</p>}
        {order.needs_report && (live || done) && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.needsReport')} {canHere('maintenance_contract.edit') && <Link className="underline" to="/controles">{t('maintenance.contracts.deposit')}</Link>}</p>}
        {order.description && order.description !== order.title && <p className="whitespace-pre-line">{order.description}</p>}
        {order.warranty_until && live && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.warrantyWarning', { date: showDates(order.warranty_until) })} {order.warranty_contact}</p>}
        {order.warranty_reason && <p className="text-sm">{t('maintenance.warrantyReasonIs', { reason: order.warranty_reason })}</p>}
        {order.safety && (live || done) && <div role="note" className="rounded border border-red-200 bg-red-50 p-3"><p className="font-semibold">{t('maintenance.safety')}</p><p className="whitespace-pre-line">{order.safety}</p></div>}
        {order.return_reason && running && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.returnedBecause', { reason: order.return_reason })}</p>}
        {order.status === 'en_attente' && <p>{[t(`maintenance.waits.${order.wait_reason as (typeof WAITS)[number]}`), order.wait_note, order.resume_on && t('maintenance.resumeOn', { date: showDates(order.resume_on) })].filter(Boolean).join(' · ')}</p>}
        {order.cancel_reason && <p>{t('maintenance.cancelledBecause', { reason: order.cancel_reason })}</p>}
        <div className="flex flex-wrap gap-2">
          {canStart && <Button className="min-h-11" variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: '/start' })}>{t(running ? 'maintenance.joinWork' : order.started_at ? 'maintenance.resume' : 'maintenance.start')}</Button>}
          {works && running && <Button className="min-h-11" variant={canStart ? 'secondary' : 'primary'} onClick={() => toggle('finish')}>{t('maintenance.finish')}</Button>}
          {works && running && <Button className="min-h-11" onClick={() => toggle('pause')}>{t('maintenance.pause')}</Button>}
          {done && canHere('work_order.check') && !order.checked_at && <Button variant={order.must_check ? 'primary' : 'secondary'} disabled={act.isPending} onClick={() => act.mutate({ action: '/check', body: { ...version, accepted: true } })}>{t('maintenance.accept')}</Button>}
          {closes && <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: '/close', body: { ...version, to_capitalise: big } })}>{t('maintenance.close')}</Button>}
          {done && canHere('work_order.check') && <Button onClick={() => toggle('return')}>{t('maintenance.sendBack')}</Button>}
          {manager && live && <Button variant={!canStart && !order.assignee_kind ? 'primary' : 'secondary'} onClick={() => toggle('plan')}>{t('maintenance.plan')}</Button>}
          {works && (running || done || order.status === 'en_attente') && <Button onClick={() => toggle('time')}>{t('maintenance.addTime')}</Button>}
          {canHere('work_order.create') && live && <Button onClick={() => toggle('edit')}>{t('maintenance.edit')}</Button>}
          {manager && live && !running && <Button onClick={() => toggle('cancel')}>{t('maintenance.cancelOrder')}</Button>}
          {manager && order.assignee_kind === 'prestataire' && order.status !== 'annule' && <Button onClick={() => { setFailure(null); openPdf(`maintenance/work-orders/${order.id}/slip`, { organisationId, establishmentId }).catch(setFailure) }}>{t('maintenance.slip')}</Button>}
          {canHere('work_order.create') && !live && !done && <LinkButton to={`/ordres-de-travail/nouveau?previous=${order.id}`}>{t('maintenance.nextOrder')}</LinkButton>}
        </div>
        {closes && canHere('maintenance_report.view') && <Tick label={t('maintenance.costs.capitalise')} checked={big} onChange={setBig} />}
        {done && order.must_check && !order.checked_at && <p className="text-sm text-neutral-600">{t('maintenance.checkFirst')}</p>}
        {order.working && <p role="status">{t('maintenance.timeRuns')}</p>}
        <ErrorMessage error={act.error ?? failure} />
      </section>
      <RoomSection order={order} />
      {panel === 'edit' && <OrderForm order={order} pending={act.isPending} error={null} submit={t('maintenance.save')} onCancel={() => setPanel('')} onSubmit={(body) => act.mutate({ action: '', method: 'PUT', body })} />}
      {panel === 'plan' && <Plan order={order} pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/plan', body: { ...version, ...body } })} />}
      {panel === 'pause' && <Pause pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/pause', body })} />}
      {panel === 'finish' && <Finish order={order} pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/finish', body })} />}
      {panel === 'time' && <Time pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/times', body })} />}
      {panel === 'return' && <Reason label={t('maintenance.returnReason')} submit={t('maintenance.sendBack')} pending={act.isPending} onSubmit={(reason) => act.mutate({ action: '/check', body: { ...version, accepted: false, reason } })} />}
      {panel === 'cancel' && <Reason label={t('maintenance.cancelReason')} submit={t('maintenance.confirmCancel')} pending={act.isPending} onSubmit={(reason) => act.mutate({ action: '/cancel', body: { ...version, reason } })} />}
      {order.tasks.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.checklistTitle')}</CardTitle>
          <ul className="space-y-1">
            {order.tasks.map((task) => (
              <li key={task.id} className="flex flex-wrap items-center justify-between gap-2">
                <label className="flex min-h-11 items-center gap-3">
                  <input type="checkbox" className="size-5" checked={task.state === 'faite'} disabled={!works || !live || !order.started_at || act.isPending} onChange={(e) => act.mutate({ action: `/tasks/${task.id}`, method: 'PUT', body: { state: e.target.checked ? 'faite' : 'a_faire' } })} />
                  <span className={task.state === 'sans_objet' ? 'text-neutral-500 line-through' : undefined}>{task.label}</span>
                </label>
                {task.needs_photo && <Badge tone="info">{t('maintenance.photoNeeded')}</Badge>}
                {task.state === 'sans_objet' && <Badge>{t('maintenance.skipped')}</Badge>}
                {works && live && order.started_at && task.state !== 'faite' && <Button aria-label={t(task.state === 'sans_objet' ? 'maintenance.unskipNamed' : 'maintenance.skipNamed', { name: task.label })} disabled={act.isPending} onClick={() => act.mutate({ action: `/tasks/${task.id}`, method: 'PUT', body: { state: task.state === 'sans_objet' ? 'a_faire' : 'sans_objet' } })}>{t(task.state === 'sans_objet' ? 'maintenance.unskip' : 'maintenance.skip')}</Button>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <OrderParts order={order} works={works} />
      {(order.cause || order.solution) && (
        <section className="space-y-2">
          <CardTitle>{t('maintenance.report')}</CardTitle>
          {order.cause && <p><strong>{t('maintenance.cause')}</strong> {order.cause}</p>}
          {order.solution && <p><strong>{t('maintenance.solution')}</strong> {order.solution}</p>}
        </section>
      )}
      {(order.photos.length > 0 || (works && (live || done))) && (
        <section className="space-y-3">
          <CardTitle>{t('maintenance.photos')}</CardTitle>
          <div className="flex flex-wrap gap-4">
            {order.photos.map((p) => <figure key={p.id} className="space-y-1"><Picture path={`maintenance/photos/${p.id}`} alt={t(`maintenance.moments.${p.moment}`)} /><figcaption className="text-sm">{t(`maintenance.moments.${p.moment}`)}</figcaption></figure>)}
          </div>
          {works && (live || done) && (
            <>
              <p className="text-sm text-neutral-600">{t('maintenance.photoPrivacy')}</p>
              <div className="grid max-w-2xl gap-4 sm:grid-cols-2">
                <FileButton path={`maintenance/work-orders/${order.id}/photos`} fields={{ moment: 'avant' }} label={t('maintenance.photoBefore')} />
                <FileButton path={`maintenance/work-orders/${order.id}/photos`} fields={{ moment: 'apres' }} label={t('maintenance.photoAfter')} />
              </div>
            </>
          )}
        </section>
      )}
      {order.times.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.timeSpent', { total: duration(order.minutes) })}</CardTitle>
          <ul className="space-y-2">
            {order.times.map((x) => (
              <li key={x.id} className="flex flex-wrap items-center justify-between gap-2">
                <span>{x.name} · {moment(x.started_at)} → {x.ended_at ? moment(x.ended_at) : t('maintenance.now')}{x.entered_later && ` · ${t('maintenance.enteredLater')}`}{x.offline && ` · ${t('maintenance.deviceHour')}`}{x.note && ` · ${x.note}`}</span>
                {works && x.ended_at && !['cloture', 'annule'].includes(order.status) && <Button aria-label={t('maintenance.removeTimeOf', { name: x.name, at: moment(x.started_at) })} disabled={act.isPending} onClick={() => { if (window.confirm(t('maintenance.removeTimeConfirm'))) act.mutate({ action: `/times/${x.id}`, method: 'DELETE' }) }}>{t('maintenance.remove')}</Button>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <OrderCosts order={order} />
      {order.requests.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.requestsOfOrder')}</CardTitle>
          <ul className="space-y-3">
            {order.requests.map((r) => (
              <li key={r.id} className="space-y-2">
                <p><Link className="underline" to={`/demandes-intervention/${r.id}`}>{r.number}</Link> {r.description} <Badge tone={REQUEST_TONES[r.status]}>{t(`maintenance.requestStatuses.${r.status}`)}</Badge></p>
                {r.photos.length > 0 && <div className="flex flex-wrap gap-3">{r.photos.map((p) => <Picture key={p} path={`maintenance/photos/${p}`} alt={t('maintenance.photoOf', { name: r.number })} />)}</div>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <Trail order={order} />
    </>
  )
}

function Trail({ order }: { order: Order }) {
  const { t } = useTranslation()
  const steps = [
    [order.created_at, t('maintenance.trail.created')],
    [order.started_at, t('maintenance.trail.started')],
    [order.finished_at, t('maintenance.trail.finished', { name: order.finished_by })],
    [order.checked_at, t('maintenance.trail.checked', { name: order.checked_by })],
    [order.closed_at, t('maintenance.trail.closed', { name: order.closed_by })],
  ].filter((s): s is [string, string] => !!s[0])
  return (
    <section>
      <CardTitle>{t('maintenance.follow')}</CardTitle>
      <ul className="space-y-1 text-sm">{steps.map(([at, label]) => <li key={label}>{moment(at)} · {label}</li>)}</ul>
      {[order.previous, ...order.following].map((o, i) => o && <p key={o.id} className="mt-2 text-sm">{t(i === 0 ? 'maintenance.previousOrder' : 'maintenance.followingOrder')} <Link className="underline" to={`/ordres-de-travail/${o.id}`}>{o.number}</Link></p>)}
    </section>
  )
}

type Submit<T = Record<string, unknown>> = { pending: boolean; onSubmit: (body: T) => void }

/** Exécutant et date ; un équipement garanti demande un motif avant de payer un prestataire. */
function Plan({ order, pending, onSubmit }: Submit & { order: Order }) {
  const { t } = useTranslation()
  const [week] = useState(() => monday(dayOf(new Date())))
  const found = useHereQuery<Planning>(`maintenance/planning?start=${week}&end=${addDays(week, 6)}`)
  const [who, setWho] = useState(order.assignee_id ? `technicien:${order.assignee_id}` : order.team_id ? `equipe:${order.team_id}` : order.assignee_kind === 'prestataire' ? `prestataire:${order.provider_id ?? ''}` : '')
  if (!found.data) return found.error ? <ErrorMessage error={found.error} /> : <Loading />
  const [kind, id] = who.split(':')
  const { technicians, teams, suppliers } = found.data
  return (
    <Form pending={pending} error={null} submit={t('maintenance.save')} onSubmit={(v) => onSubmit({
      assignee_kind: kind ?? '',
      user_id: kind === 'technicien' ? id : null,
      team_id: kind === 'equipe' ? id : null,
      provider_id: kind === 'prestataire' ? id || null : null,
      provider_name: v.provider_name ?? '',
      planned_on: v.planned_on || null,
      warranty_reason: v.warranty_reason ?? '',
    })}>
      <Select label={t('maintenance.assignee')} value={who} onChange={(e) => setWho(e.target.value)}>
        <option value="">{t('maintenance.noAssignee')}</option>
        <optgroup label={t('maintenance.technicians')}>{technicians.map((p) => <option key={p.id} value={`technicien:${p.id}`}>{p.name}</option>)}</optgroup>
        {teams.length > 0 && <optgroup label={t('maintenance.teams')}>{teams.map((x) => <option key={x.id} value={`equipe:${x.id}`}>{x.name}</option>)}</optgroup>}
        <optgroup label={t('maintenance.providers')}>
          {suppliers.map((s) => <option key={s.id} value={`prestataire:${s.id}`}>{s.name}</option>)}
          <option value="prestataire:">{t('maintenance.otherProvider')}</option>
        </optgroup>
      </Select>
      <Field name="planned_on" type="date" label={t('maintenance.plannedDate')} defaultValue={order.planned_on ?? ''} />
      {who === 'prestataire:' && <Field name="provider_name" label={t('maintenance.providerName')} defaultValue={order.provider_id ? '' : order.assignee_kind === 'prestataire' ? order.assignee : ''} maxLength={150} required />}
      {kind === 'prestataire' && order.warranty_until && <Field name="warranty_reason" label={t('maintenance.warrantyReason')} defaultValue={order.warranty_reason} maxLength={300} required />}
    </Form>
  )
}

export function Pause({ pending, onSubmit }: Submit<{ reason: (typeof WAITS)[number]; note: string; resume_on: string | null }>) {
  const { t } = useTranslation()
  const [reason, setReason] = useState<(typeof WAITS)[number]>('pause')
  const [today] = useState(() => dayOf(new Date()))
  return (
    <Form pending={pending} error={null} submit={t('maintenance.pause')} onSubmit={(v) => onSubmit({ reason, note: v.note, resume_on: v.resume_on || null })}>
      <Select label={t('maintenance.pauseReason')} value={reason} onChange={(e) => setReason(e.target.value as typeof reason)}>{WAITS.map((w) => <option key={w} value={w}>{t(`maintenance.waits.${w}`)}</option>)}</Select>
      {reason !== 'pause' && <Field name="resume_on" type="date" min={today} label={t('maintenance.resumeDate')} required />}
      <Field name="note" label={t('maintenance.note')} maxLength={300} required={reason === 'autre'} />
    </Form>
  )
}

export function Finish({ order, pending, photoKept, onSubmit }: Submit<{ cause: string; solution: string }> & { order: Order; /** Photo encore sur le téléphone. */ photoKept?: boolean }) {
  const { t } = useTranslation()
  const left = order.tasks.filter((x) => x.state === 'a_faire').length
  const missing = photoMissing(order, photoKept)
  return (
    <Form pending={pending || left > 0 || missing} error={null} submit={t('maintenance.confirmFinish')} onSubmit={(v) => onSubmit({ cause: v.cause, solution: v.solution })}>
      {left > 0 && <p role="alert">{t('maintenance.tasksLeft', { count: left })}</p>}
      {missing && <p role="alert">{t('maintenance.photoFirst')}</p>}
      <Area name="cause" label={t('maintenance.causeAsk')} defaultValue={order.cause} maxLength={2000} />
      <Area name="solution" label={t(order.is_blocking ? 'maintenance.solutionNeeded' : 'maintenance.solutionAsk')} defaultValue={order.solution} maxLength={2000} required={order.is_blocking} />
    </Form>
  )
}

function Time({ pending, onSubmit }: Submit) {
  const { t } = useTranslation()
  return (
    <Form pending={pending} error={null} submit={t('maintenance.addTime')} onSubmit={(v) => onSubmit({ started_at: new Date(v.from).toISOString(), ended_at: new Date(v.to).toISOString(), note: v.note })}>
      <Field name="from" type="datetime-local" label={t('maintenance.from')} required />
      <Field name="to" type="datetime-local" label={t('maintenance.to')} required />
      <Field name="note" label={t('maintenance.note')} maxLength={200} />
    </Form>
  )
}

function Reason({ label, submit, pending, onSubmit }: { label: string; submit: string; pending: boolean; onSubmit: (reason: string) => void }) {
  return <Form pending={pending} error={null} submit={submit} onSubmit={(v) => onSubmit(v.reason)}><Field name="reason" label={label} maxLength={300} required /></Form>
}

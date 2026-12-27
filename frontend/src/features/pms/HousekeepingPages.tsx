import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type Schemas = components['schemas']
type Board = Schemas['Board']
type BoardRoom = Schemas['BoardRoom']
type Task = Schemas['Task']
type MyTask = Schemas['MyTask']
type Housekeeper = Schemas['Housekeeper']
type Issue = Schemas['Issue']

const CLEAN: Record<string, string> = {
  sale: 'border-red-500 bg-red-50',
  propre: 'border-brand-300 bg-brand-50',
  inspectee: 'border-brand-700 bg-brand-100',
}

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

/** Signaler une panne (10.3) ; bloquante, elle met la chambre hors service. */
function useReport(roomId: string) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const report = useOrgMutation<Issue, { description: string; blocking: boolean }>((v) => ({
    path: `pms/rooms/${roomId}/issues`, here: true, body: v,
  }))
  const ask = () => {
    const description = window.prompt(t('housekeeping.issuePrompt'))
    if (!description?.trim()) return
    const blocking = canHere('room.block') && window.confirm(t('housekeeping.blockingConfirm'))
    report.mutate({ description, blocking })
  }
  return { ask, report }
}

/** E78 Ménage : plan des chambres par état, liste du jour et répartition. */
export function HousekeepingPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const board = useHereQuery<Board>('pms/housekeeping/board')
  const staff = useHereQuery<Housekeeper[]>('pms/housekeeping/staff')
  const [chosen, setChosen] = useState<string[]>([])
  const plan = useOrgMutation<Task[], void>(() => ({ path: 'pms/housekeeping/plan', here: true }))
  const propose = useOrgMutation<Task[], void>(() => ({
    path: 'pms/housekeeping/propose', here: true, body: { member_ids: chosen },
  }))
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.housekeeping')} />
  const rooms = board.data?.rooms ?? []
  const floors = [...new Set(rooms.map((r) => r.floor || '—'))]
  const todo = rooms.filter((r) => r.task && r.task.status !== 'terminee').length
  return (
    <AdminPage title={t('menu.pms.housekeeping')} loading={board.isPending} error={board.error} wide>
      {board.data && (
        <p>
          {t('housekeeping.summary', { date: board.data.day, todo })}
          {board.data.inspection_required ? ` · ${t('housekeeping.inspectionOn')}` : ` · ${t('housekeeping.inspectionOff')}`}
        </p>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <Button disabled={plan.isPending} onClick={() => plan.mutate()}>{t('housekeeping.plan')}</Button>
        <fieldset className="flex flex-wrap gap-3">
          <legend className="text-sm font-medium">{t('housekeeping.people')}</legend>
          {staff.data?.map((m) => (
            <label key={m.id} className="flex gap-1">
              <input type="checkbox" checked={chosen.includes(m.id)}
                onChange={(e) => setChosen(e.target.checked ? [...chosen, m.id] : chosen.filter((x) => x !== m.id))} />
              {m.name}
            </label>
          ))}
        </fieldset>
        <Button disabled={!chosen.length || propose.isPending} onClick={() => propose.mutate()}>{t('housekeeping.propose')}</Button>
      </div>
      <ErrorMessage error={plan.error ?? propose.error} />
      <p className="flex flex-wrap gap-2 text-xs">
        {Object.keys(CLEAN).map((state) => (
          <span key={state} className={`rounded border px-1 ${CLEAN[state]}`}>{t(`pms.cleanliness.${state}`)}</span>
        ))}
      </p>
      {floors.map((floor) => (
        <section key={floor} className="space-y-2">
          <h2 className="font-medium">{t('housekeeping.floor', { floor })}</h2>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 lg:grid-cols-6">
            {rooms.filter((r) => (r.floor || '—') === floor).map((r) => (
              <RoomCard key={r.id} room={r} staff={staff.data ?? []} inspection={!!board.data?.inspection_required} />
            ))}
          </div>
        </section>
      ))}
    </AdminPage>
  )
}

function RoomCard({ room: r, staff, inspection }: { room: BoardRoom; staff: Housekeeper[]; inspection: boolean }) {
  const { t } = useTranslation()
  const inspect = useOrgMutation<null, { passed: boolean; reason: string }>((v) => ({
    path: `pms/rooms/${r.id}/inspect`, here: true, body: v,
  }))
  const assign = useOrgMutation<Task, string>((memberId) => ({
    path: `pms/housekeeping/tasks/${r.task?.id}/assign`, here: true, body: { member_id: memberId || null },
  }))
  const { ask, report } = useReport(r.id)
  const badges = [
    r.out_of_service && t('housekeeping.badges.outOfService'),
    r.occupied && t('housekeeping.badges.occupied'),
    r.departure_today && t('housekeeping.badges.departure'),
    r.arrival_today && t('housekeeping.badges.arrival'),
    r.service_request === 'ne_pas_deranger' && t('housekeeping.badges.dnd'),
    r.open_issues > 0 && t('housekeeping.badges.issues', { count: r.open_issues }),
  ].filter(Boolean)
  return (
    <article className={`space-y-1 rounded border-2 p-2 text-sm ${CLEAN[r.cleanliness] ?? ''}`} aria-label={r.number}>
      <p className="font-medium">{r.number} <span className="text-xs text-neutral-600">{r.room_type_code}</span></p>
      <p className="text-xs">{t(`pms.cleanliness.${r.cleanliness}`)}{badges.length > 0 && ` · ${badges.join(' · ')}`}</p>
      {r.requests && <p className="whitespace-pre-line text-xs italic">{r.requests}</p>}
      {r.task && (
        <>
          <p className="text-xs">{t(`housekeeping.reasons.${r.task.reason}`)} · {t(`housekeeping.statuses.${r.task.status}`)}</p>
          <Select label={t('housekeeping.assignee')} value={r.task.assignee_id ?? ''} onChange={(e) => assign.mutate(e.target.value)}>
            <option value="">{t('housekeeping.nobody')}</option>
            {staff.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </Select>
        </>
      )}
      <div className="flex flex-wrap gap-1">
        {inspection && r.cleanliness === 'propre' && (
          <>
            <button type="button" className="underline" onClick={() => inspect.mutate({ passed: true, reason: '' })}>{t('housekeeping.inspectOk')}</button>
            <button type="button" className="underline" onClick={() => {
              const reason = window.prompt(t('housekeeping.refuseReason'))
              if (reason?.trim()) inspect.mutate({ passed: false, reason })
            }}>{t('housekeeping.inspectRefuse')}</button>
          </>
        )}
        <button type="button" className="underline" onClick={ask}>{t('housekeeping.report')}</button>
      </div>
      <ErrorMessage error={inspect.error ?? assign.error ?? report.error} />
    </article>
  )
}

/** E79 Mes tâches : gros boutons, utilisables sur téléphone (10.2). */
export function MyTasksPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const tasks = useHereQuery<MyTask[]>('pms/housekeeping/my-tasks')
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.myTasks')} />
  return (
    <AdminPage title={t('menu.pms.myTasks')} loading={tasks.isPending} error={tasks.error}>
      {tasks.data?.length === 0 && <p>{t('housekeeping.noTask')}</p>}
      <ul className="space-y-3">
        {tasks.data?.map((task) => <TaskCard key={task.id} task={task} />)}
      </ul>
    </AdminPage>
  )
}

function TaskCard({ task }: { task: MyTask }) {
  const { t } = useTranslation()
  // Le client reste : le linge n'est pas toujours remplacé.
  const [linen, setLinen] = useState(task.reason !== 'recouche')
  const step = useOrgMutation<Task, 'start' | 'finish'>((which) => ({
    path: `pms/housekeeping/tasks/${task.id}/${which}`, here: true, ...(which === 'finish' && task.asks_linen && { body: { linen_changed: linen } }),
  }))
  const service = useOrgMutation<null, string>((request) => ({
    path: `pms/rooms/${task.room_id}/service`, here: true, body: { request },
  }))
  const { ask, report } = useReport(task.room_id)
  const { canHere } = useOrganisation()
  const found = useOrgMutation<null, string>((description) => ({
    path: 'pms/lost-items', here: true, body: { description, room_id: task.room_id },
  }))
  const dnd = task.service_request === 'ne_pas_deranger'
  return (
    <li className={`space-y-2 rounded border-2 p-3 ${CLEAN[task.cleanliness] ?? ''}`}>
      <p className="text-xl font-semibold">{t('housekeeping.room', { number: task.room_number })}
        <span className="ml-2 text-sm font-normal">{task.room_type_code} · {t(`housekeeping.reasons.${task.reason}`)}</span>
      </p>
      <p>{t(`housekeeping.statuses.${task.status}`)}{dnd && ` · ${t('housekeeping.badges.dnd')}`}</p>
      {task.requests && <p className="whitespace-pre-line italic">{t('housekeeping.requests', { text: task.requests })}</p>}
      {task.asks_linen && task.status !== 'terminee' && <label className="flex min-h-11 items-center gap-2"><input type="checkbox" checked={linen} onChange={(e) => setLinen(e.target.checked)} /> {t('housekeeping.linenChanged')}</label>}
      <div className="grid grid-cols-2 gap-3">
        {task.status === 'a_faire' && (
          <Button variant="primary" className="py-4 text-lg" disabled={step.isPending || dnd} onClick={() => step.mutate('start')}>{t('housekeeping.start')}</Button>
        )}
        {task.status !== 'terminee' && (
          <Button variant="primary" className="py-4 text-lg" disabled={step.isPending} onClick={() => step.mutate('finish')}>{t('housekeeping.finish')}</Button>
        )}
        <Button className="py-4 text-lg" onClick={ask}>{t('housekeeping.report')}</Button>
        {canHere('lost_item.report') && (
          <Button className="py-4 text-lg" onClick={() => {
            const description = window.prompt(t('lostItems.prompt'))
            if (description?.trim()) found.mutate(description)
          }}>{t('lostItems.add')}</Button>
        )}
        {task.service_request !== null && (
          <Button className="py-4 text-lg" onClick={() => service.mutate(dnd ? 'a_nettoyer' : 'ne_pas_deranger')}>
            {dnd ? t('housekeeping.clearDnd') : t('housekeeping.setDnd')}
          </Button>
        )}
      </div>
      {found.isSuccess && <p role="status">{t('lostItems.recorded')}</p>}
      <ErrorMessage error={step.error ?? service.error ?? report.error ?? found.error} />
    </li>
  )
}

/** Signalements (10.3) : ouverts, puis réglés. */
export function IssuesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [status, setStatus] = useState('ouvert')
  const issues = useHereQuery<Issue[]>(`pms/issues?status=${status}`)
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.issues')} />
  return (
    <AdminPage title={t('menu.pms.issues')} loading={issues.isPending} error={issues.error}>
      <Select label={t('housekeeping.issueStatus')} value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="ouvert">{t('housekeeping.issueStatuses.ouvert')}</option>
        <option value="resolu">{t('housekeeping.issueStatuses.resolu')}</option>
      </Select>
      {issues.data?.length === 0 && <p>{t('housekeeping.noIssue')}</p>}
      <ul className="divide-y">
        {issues.data?.map((issue) => <IssueRow key={issue.id} issue={issue} canResolve={canHere('room_issue.resolve')} />)}
      </ul>
    </AdminPage>
  )
}

function IssueRow({ issue, canResolve }: { issue: Issue; canResolve: boolean }) {
  const { t } = useTranslation()
  const resolve = useOrgMutation<Issue, string>((resolution) => ({
    path: `pms/issues/${issue.id}/resolve`, here: true, body: { resolution },
  }))
  return (
    <li className="space-y-1 py-2">
      <p>
        <strong>{t('housekeeping.room', { number: issue.room_number })}</strong> · {issue.description}
        {issue.blocking && ` · ${t('housekeeping.blocking')}`}
      </p>
      <p className="text-sm text-neutral-600">
        {new Date(issue.created_at).toLocaleString()}
        {issue.resolution && ` · ${issue.resolution}`}
      </p>
      {issue.status === 'ouvert' && issue.followed && <p className="text-sm">{t('housekeeping.followed', { number: issue.maintenance_reference })}</p>}
      {issue.status === 'ouvert' && canResolve && !issue.followed && (
        <Button disabled={resolve.isPending} onClick={() => {
          const resolution = window.prompt(t('housekeeping.resolutionPrompt'))
          if (resolution !== null) resolve.mutate(resolution)
        }}>{t('housekeeping.resolve')}</Button>
      )}
      <ErrorMessage error={resolve.error} />
    </li>
  )
}

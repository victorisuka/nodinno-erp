import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { showDates } from '@/lib/dates'
import { DepartureFields, HeldItems } from './JourneySections'
import { JOURNEY_KINDS, JOURNEY_TONES, TASK_OWNERS, isoToday, type Journey, type JourneyRow, type JourneyTask } from './model'
import { HrPage, JourneyLine } from './shared'

/** E231 : arrivées et départs en cours. */
export function JourneysPage() {
  const { t } = useTranslation()
  const [closed, setClosed] = useState(false)
  const list = useHereQuery<JourneyRow[]>(`hr/journeys?closed=${closed}`)
  return (
    <HrPage title={t('menu.hr.journeys')} subtitle={t('hr.journeys.help')} error={list.error} loading={list.isPending}>
      {JOURNEY_KINDS.map((kind) => {
        const rows = list.data?.filter((j) => j.kind === kind) ?? []
        return (
          <section key={kind} className="space-y-3">
            <CardTitle>{t(`hr.journeys.kinds.${kind}`)}</CardTitle>
            {rows.length === 0 && <p>{t(closed ? 'hr.journeys.noneClosed' : `hr.journeys.none.${kind}`)}</p>}
            <ul className="divide-y">{rows.map((j) => <JourneyLine key={j.id} row={j} />)}</ul>
          </section>
        )
      })}
      <Tick label={t('hr.journeys.showClosed')} checked={closed} onChange={setClosed} />
    </HrPage>
  )
}

export function JourneyPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const found = useHereQuery<Journey>(`hr/journeys/${id}`)
  const row = found.data
  return (
    <HrPage title={row ? t(`hr.journeys.of.${row.kind}`, { name: row.employee }) : t('menu.hr.journeys')} back="/arrivees-departs" loading={found.isPending} error={found.error}
      actions={row && <LinkButton to={`/salaries/${row.employee_id}`}>{t('hr.journeys.openFile')}</LinkButton>}>
      {row && (
        <>
          <Summary row={row} />
          <Tasks row={row} />
          {row.to_return && (
            <section className="space-y-3">
              <CardTitle>{t('hr.departure.toReturn')}</CardTitle>
              <HeldItems data={row.to_return} editable={canHere('issued_item.manage') && row.status !== 'termine'} />
            </section>
          )}
        </>
      )}
    </HrPage>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><dt className="text-sm text-neutral-600">{label}</dt><dd>{children}</dd></div>
}

function Summary({ row }: { row: Journey }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const leaving = row.kind === 'depart'
  const path = `hr/journeys/${row.id}`
  const change = useOrgMutation<Journey, Record<string, string>>((v) => ({ path, method: 'PUT', here: true, body: { version: row.version, day: v.day, reason: v.reason, access: v.access } }), () => setOpen(''))
  const act = useOrgMutation<Journey, 'cancel' | 'complete'>((name) => ({ path: `${path}/${name}`, here: true, body: { version: row.version } }), () => setOpen(''))
  const toggle = (key: string) => { act.reset(); change.reset(); setOpen(open === key ? '' : key) }
  const left = row.tasks_total - row.tasks_done
  const mayCancel = leaving ? row.can_change : row.can_run
  return (
    <section className="space-y-4">
      <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
        <Fact label={t('hr.journeys.status')}><Badge tone={JOURNEY_TONES[row.status]}>{t(`hr.journeys.statuses.${row.status}`)}</Badge></Fact>
        <Fact label={t(leaving ? 'hr.departure.lastDay' : 'hr.journeys.firstDay')}>{showDates(row.day)}</Fact>
        {row.reason && <Fact label={t('hr.contract.endReason')}>{t(`hr.contract.endReasons.${row.reason}`)}</Fact>}
        {row.announced_on && <Fact label={t('hr.departure.announcedOn')}>{showDates(row.announced_on)}</Fact>}
        {leaving && row.has_account && row.access && <Fact label={t('hr.departure.access')}>{t(`hr.departure.accessEnds.${row.access}`)}</Fact>}
        {row.closed_at && <Fact label={t('hr.journeys.closedBy')}>{[row.closed_by, new Date(row.closed_at).toLocaleDateString()].filter(Boolean).join(', ')}</Fact>}
      </dl>
      {(mayCancel || row.can_complete) && (
        <div className="flex flex-wrap gap-2">
          {row.can_complete && <Button variant="primary" onClick={() => toggle('complete')} disabled={left > 0}>{t('hr.departure.complete')}</Button>}
          {row.can_change && <Button onClick={() => toggle('change')}>{t(open === 'change' ? 'common.cancel' : 'hr.departure.change')}</Button>}
          {mayCancel && <Button onClick={() => toggle('cancel')}>{t(leaving ? 'hr.departure.cancel' : 'hr.journeys.cancelArrival')}</Button>}
        </div>
      )}
      {row.can_complete && left > 0 && <p className="text-sm text-neutral-600">{t('hr.departure.tasksLeft', { count: left })}</p>}
      {open === 'change' && (
        <div className="card">
          <Form onSubmit={change.mutate} pending={change.isPending} error={change.error} submit={t('hr.save')}><DepartureFields row={row} account={row.has_account} /></Form>
        </div>
      )}
      {(open === 'cancel' || open === 'complete') && (
        <div className="card space-y-3">
          <p>{t(open === 'complete' ? 'hr.departure.completeConfirm' : leaving ? 'hr.departure.cancelConfirm' : 'hr.journeys.cancelConfirm')}</p>
          <ErrorMessage error={act.error} />
          <div className="flex gap-2">
            <Button variant={open === 'complete' ? 'primary' : 'danger'} disabled={act.isPending} onClick={() => act.mutate(open)}>{t(open === 'complete' ? 'hr.departure.completeNow' : leaving ? 'hr.departure.cancelNow' : 'hr.journeys.cancelNow')}</Button>
            <Button onClick={() => toggle('')}>{t('common.back')}</Button>
          </div>
        </div>
      )}
    </section>
  )
}

function Tasks({ row }: { row: Journey }) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const [owner, setOwner] = useState('rh')
  const add = useOrgMutation<Journey, Record<string, string>>((v) => ({ path: `hr/journeys/${row.id}/tasks`, here: true, body: { label: v.label, owner, person_id: v.person_id || null, due_on: v.due_on } }), () => setAdding(false))
  return (
    <section className="space-y-3">
      <CardTitle action={row.can_run && <Button onClick={() => { add.reset(); setAdding(!adding) }}>{t(adding ? 'common.cancel' : 'hr.journeys.addTask')}</Button>}>{t('hr.journeys.tasks')}</CardTitle>
      {adding && (
        <div className="card">
          <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('hr.save')}>
            <Field name="label" label={t('hr.journeys.task')} maxLength={200} required />
            <Field name="due_on" type="date" label={t('hr.journeys.dueOn')} defaultValue={row.day} required />
            <OwnerFields owner={owner} onOwner={setOwner} people={row.people} />
          </Form>
        </div>
      )}
      {row.tasks.length === 0 && !adding && <p>{t('hr.journeys.noTask')}</p>}
      <ul className="divide-y">{row.tasks.map((task) => <Task key={task.id} row={task} live={['annonce', 'en_cours'].includes(row.status)} canWaive={row.can_run} />)}</ul>
    </section>
  )
}

export function OwnerFields({ owner, onOwner, people, person }: { owner: string; onOwner: (owner: string) => void; people: readonly { id: string; name: string }[]; person?: string | null }) {
  const { t } = useTranslation()
  return (
    <>
      <Select label={t('hr.journeys.owner')} value={owner} onChange={(e) => onOwner(e.target.value)}>
        {TASK_OWNERS.map((o) => <option key={o} value={o}>{t(`hr.journeys.owners.${o}`)}</option>)}
      </Select>
      {owner === 'personne' && (
        <Select name="person_id" label={t('hr.journeys.person')} defaultValue={person ?? ''} required>
          <option value="" disabled>{t('hr.choose')}</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      )}
    </>
  )
}

function Task({ row, live, canWaive }: { row: JourneyTask; live: boolean; canWaive: boolean }) {
  const { t } = useTranslation()
  const [waiving, setWaiving] = useState(false)
  const send = useOrgMutation<Journey, { done: boolean; waived_reason?: string }>((body) => ({ path: `hr/journey-tasks/${row.id}`, here: true, body: { version: row.version, ...body } }), () => setWaiving(false))
  const closed = !!row.closed_at
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p><strong>{row.label}</strong> {closed ? <Badge tone={row.waived_reason ? 'neutral' : 'good'}>{t(row.waived_reason ? 'hr.journeys.waived' : 'hr.journeys.done')}</Badge> : live && row.due_on < isoToday() && <Badge tone="critical">{t('hr.journeys.overdue')}</Badge>}</p>
          <p className="text-sm text-neutral-600">{showDates(t('hr.journeys.due', { date: row.due_on }))} · {row.person ? `${row.person}${row.owner === 'chef' ? ` (${t('hr.journeys.owners.chef')})` : ''}` : t(`hr.journeys.owners.${row.owner}`)}{closed && row.closed_by && ` · ${t('hr.journeys.by', { name: row.closed_by })}`}</p>
          {row.waived_reason && <p className="text-sm">{row.waived_reason}</p>}
        </div>
        <span className="flex flex-wrap gap-2">
          {!closed && row.can_do && <Button variant="primary" aria-label={t('hr.journeys.doNamed', { name: row.label })} disabled={send.isPending} onClick={() => send.mutate({ done: true })}>{t('hr.journeys.do')}</Button>}
          {!closed && canWaive && <Button aria-label={t('hr.journeys.waiveNamed', { name: row.label })} onClick={() => { send.reset(); setWaiving(!waiving) }}>{t(waiving ? 'common.cancel' : 'hr.journeys.waive')}</Button>}
          {closed && row.can_do && <Button aria-label={t('hr.journeys.reopenNamed', { name: row.label })} disabled={send.isPending} onClick={() => send.mutate({ done: false })}>{t('hr.journeys.reopen')}</Button>}
        </span>
      </div>
      {waiving && (
        <div className="card">
          <Form onSubmit={(v) => send.mutate({ done: false, waived_reason: v.waived_reason })} pending={send.isPending} error={send.error} submit={t('hr.journeys.saveWaive')}>
            <Field name="waived_reason" label={t('hr.journeys.whyWaive')} maxLength={300} required />
          </Form>
        </div>
      )}
      {!waiving && <ErrorMessage error={send.error} />}
    </li>
  )
}

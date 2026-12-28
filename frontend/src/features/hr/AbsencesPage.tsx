import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { monthName } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { cn } from '@/lib/utils'
import { isoToday, monthDays, shiftMonth, type LeaveBoard, type LeaveRow } from './model'
import { LeaveAnswer } from './LeaveAnswer'
import { HrPage } from './shared'

/** E226 : ce qui attend une réponse, le calendrier du mois et les périodes fermées. */
export function AbsencesPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const [panel, setPanel] = useState<'enter' | 'close' | ''>('')
  const month = `${(params.get('mois') ?? isoToday()).slice(0, 7)}-01`
  const department = params.get('service') ?? ''
  const go = (values: { mois?: string; service?: string }) => setParams({ mois: month.slice(0, 7), service: department, ...values }, { replace: true })
  const found = useHereQuery<LeaveBoard>(`hr/leave-requests?month=${month}${department && `&department=${department}`}`)
  const board = found.data
  const title = `${monthName(Number(month.slice(5, 7)))} ${month.slice(0, 4)}`
  return (
    <HrPage wide title={t('menu.hr.leaves')} subtitle={title} loading={found.isPending} error={found.error}
      actions={(
        <>
          <Button onClick={() => go({ mois: shiftMonth(month, -1) })}>{t('common.previous')}</Button>
          <Button onClick={() => go({ mois: isoToday().slice(0, 7) })}>{t('hr.leave.thisMonth')}</Button>
          <Button onClick={() => go({ mois: shiftMonth(month, 1) })}>{t('common.next')}</Button>
          <Button variant="primary" onClick={() => setPanel(panel === 'enter' ? '' : 'enter')}>{t(panel === 'enter' ? 'common.cancel' : 'hr.leave.enter')}</Button>
        </>
      )}>
      {board && (
        <>
          {board.departments.length > 1 && (
            <div className="max-w-sm">
              <Select label={t('hr.department')} value={department} onChange={(e) => go({ service: e.target.value })}>
                <option value="">{t('hr.allDepartments')}</option>
                {board.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </Select>
            </div>
          )}
          {panel === 'enter' && <EnterForm board={board} onDone={() => setPanel('')} />}
          <section className="space-y-3">
            <CardTitle>{t('hr.leave.waiting', { count: board.waiting.length })}</CardTitle>
            {board.waiting.length === 0 && <p>{t('hr.leave.nothingWaiting')}</p>}
            <ul className="divide-y">{board.waiting.map((row) => <LeaveAnswer key={row.id} row={row} />)}</ul>
          </section>
          <Calendar board={board} />
          <Granted rows={board.rows} />
          <Closed board={board} open={panel === 'close'} onToggle={() => setPanel(panel === 'close' ? '' : 'close')} />
        </>
      )}
    </HrPage>
  )
}

function EnterForm({ board, onDone }: { board: LeaveBoard; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<LeaveRow, Record<string, string>>((body) => ({ path: 'hr/leave-requests', here: true, body }), onDone)
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.leave.enter')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.leave.enterHelp')}</p>
      <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={(v) => save.mutate(v)}>
        <Select name="employee_id" label={t('hr.employee')} required defaultValue="">
          <option value="">{t('hr.choose')}</option>
          {board.people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        <Select name="type_id" label={t('hr.leave.type')} required defaultValue="">
          <option value="">{t('hr.choose')}</option>
          {board.types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
        <Field name="starts_on" type="date" label={t('hr.leave.first')} required />
        <Field name="ends_on" type="date" label={t('hr.leave.last')} required />
      </Form>
    </section>
  )
}

/** Une ligne par personne absente. « A » se lit sans couleur ; le motif n'y figure jamais. */
function Calendar({ board }: { board: LeaveBoard }) {
  const { t } = useTranslation()
  const all = monthDays(board.month)
  const people = [...new Map(board.rows.map((r) => [r.employee_id, r.employee])).entries()]
  const holiday = (day: string) => board.holidays.find((h) => h.day === day)?.name
  const off = (day: string) => !!holiday(day) || new Date(`${day}T12:00`).getDay() === 0
  const absent = (day: string) => new Set(board.rows.filter((r) => r.starts_on <= day && day <= r.ends_on).map((r) => r.employee_id))
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.leave.calendar')}</CardTitle>
      {people.length === 0 && <p>{t('hr.leave.nobodyAway')}</p>}
      {people.length > 0 && (
        <div className="overflow-x-auto">
          <table className="text-sm">
            <caption className="sr-only">{t('hr.leave.calendar')}</caption>
            <thead>
              <tr>
                <th scope="col" className="sticky left-0 bg-white pr-3 text-left">{t('hr.employee')}</th>
                {all.map((d) => <th key={d} scope="col" title={holiday(d)} className={cn('min-w-7 px-1 text-center font-normal', off(d) && 'bg-neutral-100')}>{Number(d.slice(8))}</th>)}
              </tr>
            </thead>
            <tbody>
              {people.map(([id, name]) => (
                <tr key={id} className="border-t">
                  <th scope="row" className="sticky left-0 whitespace-nowrap bg-white pr-3 text-left font-normal">{name}</th>
                  {all.map((d) => <td key={d} className={cn('px-1 py-1 text-center', off(d) && 'bg-neutral-100', absent(d).has(id) && 'bg-amber-100 font-semibold')}>{absent(d).has(id) && <abbr title={t('hr.leave.away')} className="no-underline">{t('hr.leave.awayLetter')}</abbr>}</td>)}
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t">
                <th scope="row" className="sticky left-0 whitespace-nowrap bg-white pr-3 text-left">{t('hr.leave.total')}</th>
                {all.map((d) => <td key={d} className={cn('px-1 py-1 text-center', off(d) && 'bg-neutral-100')}>{absent(d).size || ''}</td>)}
              </tr>
            </tfoot>
          </table>
        </div>
      )}
      {board.holidays.length > 0 && <p className="text-sm text-neutral-600">{t('hr.leave.holidays')} {board.holidays.map((h) => showDates(`${h.day} (${h.name})`)).join(', ')}</p>}
    </section>
  )
}

function Granted({ rows }: { rows: LeaveRow[] }) {
  const { t } = useTranslation()
  if (rows.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.leave.granted')}</CardTitle>
      <ul className="divide-y">{rows.map((row) => <LeaveAnswer key={row.id} row={row} />)}</ul>
    </section>
  )
}

function Closed({ board, open, onToggle }: { board: LeaveBoard; open: boolean; onToggle: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<unknown, Record<string, string>>((v) => ({ path: 'hr/closed-periods', here: true, body: { ...v, department_id: v.department_id || null, ends_on: v.ends_on || null, max_absent: Number(v.max_absent) } }), onToggle)
  const drop = useOrgMutation<void, string>((id) => ({ path: `hr/closed-periods/${id}`, method: 'DELETE', here: true }))
  if (!board.can_close && board.closed.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle action={board.can_close && <Button onClick={onToggle}>{t(open ? 'common.cancel' : 'hr.leave.close')}</Button>}>{t('hr.leave.closed')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.leave.closedHelp')}</p>
      {open && (
        <div className="card">
          <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={(v) => save.mutate(v)}>
            <Field name="reason" label={t('hr.leave.closedReason')} maxLength={120} required />
            <Select name="department_id" label={t('hr.department')} defaultValue="">
              <option value="">{t('hr.leave.eachDepartment')}</option>
              {board.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
            <Field name="starts_on" type="date" label={t('hr.leave.first')} required />
            <Field name="ends_on" type="date" label={t('hr.leave.lastOptional')} />
            <Field name="max_absent" type="number" min={0} max={500} defaultValue={0} label={t('hr.leave.maxAbsent')} required />
          </Form>
        </div>
      )}
      <ErrorMessage error={drop.error} />
      {board.closed.length === 0 && <p>{t('hr.leave.noClosed')}</p>}
      <ul className="divide-y">
        {board.closed.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <p><strong>{c.reason}</strong> <Badge tone="warning">{t(c.max_absent ? 'hr.leave.limited' : 'hr.leave.noLeave', { count: c.max_absent ?? 0 })}</Badge><br />
              <span className="text-sm text-neutral-600">{c.department || t('hr.leave.eachDepartment')} · {showDates(c.ends_on ? t('hr.fromTo', { start: c.starts_on, end: c.ends_on }) : t('hr.since', { start: c.starts_on }))}</span></p>
            {board.can_close && <Button aria-label={t('hr.leave.reopenNamed', { name: c.reason })} disabled={drop.isPending} onClick={() => drop.mutate(c.id)}>{t('hr.leave.reopen')}</Button>}
          </li>
        ))}
      </ul>
    </section>
  )
}

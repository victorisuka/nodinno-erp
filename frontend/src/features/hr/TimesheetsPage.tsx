import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { addDays, duration } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { SHEET_TONES, dayName, isIncomplete, sheetGroup, sheetKey, type Sheet, type SheetWeek } from './model'
import { WeekHoursSection } from './HoursTable'
import { SheetEntries, SheetMarks } from './SheetDetail'
import { HrPage } from './shared'

const GROUPS = ['look', 'ready', 'running', 'done'] as const
const dayText = (day: string) => showDates(`${dayName(day)} ${day}`)

/** E224 : les écarts d'abord ; les journées sans écart se valident d'un seul geste. */
export function TimesheetsPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const week = params.get('semaine') ?? ''
  const department = params.get('service') ?? ''
  const query = new URLSearchParams({ ...(week && { week }), ...(department && { department }) }).toString()
  const found = useHereQuery<SheetWeek>(`hr/timesheets${query && `?${query}`}`)
  const board = found.data
  const go = (values: { semaine?: string; service?: string }) => setParams({ semaine: board?.week ?? week, service: board?.department_id ?? department, ...values }, { replace: true })
  const validate = useOrgMutation<{ count: number }, Sheet[]>((rows) => ({ path: 'hr/timesheets/validate', here: true, body: { rows: rows.map((r) => ({ ...sheetKey(r), worked: r.worked })) } }))
  return (
    <HrPage title={t('menu.hr.timesheets')} subtitle={board && showDates(t('hr.planning.weekOf', { week: board.week }))} loading={found.isPending} error={found.error}
      actions={board && (
        <>
          <Button onClick={() => go({ semaine: addDays(board.week, -7) })}>{t('common.previous')}</Button>
          <Button onClick={() => go({ semaine: board.today })}>{t('hr.planning.thisWeek')}</Button>
          <Button disabled={addDays(board.week, 7) > board.today} onClick={() => go({ semaine: addDays(board.week, 7) })}>{t('common.next')}</Button>
        </>
      )}>
      {board && (
        <>
          {board.departments.length === 0 && <p>{t('hr.planning.noDepartment')}</p>}
          {board.departments.length > 1 && (
            <div className="max-w-sm">
              <Select label={t('hr.department')} value={board.department_id ?? ''} onChange={(e) => go({ service: e.target.value })}>
                {board.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </Select>
            </div>
          )}
          <ErrorMessage error={validate.error} />
          {board.rows.length === 0 && board.departments.length > 0 && <p>{t('hr.time.nothing')}</p>}
          {GROUPS.map((group) => {
            const rows = board.rows.filter((r) => sheetGroup(r) === group)
            const mine = rows.filter((r) => !r.own)
            return rows.length > 0 && (
              <section key={group} className="space-y-3">
                <CardTitle action={group === 'ready' && mine.length > 0 && <Button variant="primary" disabled={validate.isPending} onClick={() => validate.mutate(mine)}>{t('hr.time.validateAll', { count: mine.length })}</Button>}>{t(`hr.time.groups.${group}`, { count: rows.length })}</CardTitle>
                {group === 'look' && <p className="text-sm text-neutral-600">{t('hr.time.lookHelp', { minutes: board.tolerance })}</p>}
                <ul className="divide-y">
                  {rows.map((row) => <Day key={row.employee_id + row.day} row={row} open={group === 'look'} canCorrect={board.can_correct} onValidate={() => validate.mutate([row])} busy={validate.isPending} />)}
                </ul>
              </section>
            )
          })}
          <Totals rows={board.rows} />
          <WeekHoursSection query={query && `?${query}`} />
        </>
      )}
    </HrPage>
  )
}

type Step = '' | 'correct' | 'planned' | 'refuse' | 'pause' | 'keep'

function Day({ row, open, canCorrect, onValidate, busy }: { row: Sheet; open: boolean; canCorrect: boolean; onValidate: () => void; busy: boolean }) {
  const { t } = useTranslation()
  const [shown, setShown] = useState(open)
  const [step, setStep] = useState<Step>('')
  const who = t('hr.time.dayOf', { name: row.employee, day: dayText(row.day) })
  const close = () => setStep('')
  const decide = useOrgMutation<Sheet, Partial<Sheet>>((values) => ({
    path: 'hr/timesheets/decide', here: true,
    body: { ...sheetKey(row), early_ok: row.early_ok, extra_ok: row.extra_ok, break_minutes: row.break_minutes, note: row.note, ...values },
  }), close)
  const keep = useOrgMutation<Sheet, Record<string, string>>((v) => ({ path: 'hr/timesheets/maintain', here: true, body: { ...sheetKey(row), ...v } }), close)
  const planned = useOrgMutation<Sheet, Record<string, string>>((v) => ({ path: 'hr/time-entries/as-planned', here: true, body: { ...sheetKey(row), ...v } }), close)
  const go = (next: Step) => { decide.reset(); keep.reset(); planned.reset(); setStep(step === next ? '' : next) }
  const disputed = row.status === 'contestee'
  const waits = row.extra > 0 && (row.codes.includes('DEPASSEMENT') || row.codes.includes('SANS_CRENEAU'))
  const complete = !isIncomplete(row)
  const time = duration(row.extra)
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p><strong>{row.employee}</strong> · {dayText(row.day)}<br />
          <span className="text-sm text-neutral-600">{t('hr.time.kept', { time: duration(row.worked) })}</span></p>
        <span className="flex flex-wrap items-center gap-2">
          <SheetMarks row={row} />
          {row.status !== 'ouverte' && <Badge tone={SHEET_TONES[row.status]}>{t(`hr.time.statuses.${row.status}`)}</Badge>}
          <Button aria-expanded={shown} aria-label={t('hr.time.detailOf', { who })} onClick={() => setShown(!shown)}>{t(shown ? 'hr.time.hide' : 'hr.time.detail')}</Button>
        </span>
      </div>
      {shown && (
        <div className="space-y-3 border-l-2 border-neutral-200 pl-4">
          <SheetEntries row={row} />
          {row.own ? <p className="text-sm">{t('hr.time.own')}</p> : (
            <>
              <div className="flex flex-wrap gap-2">
                {waits && row.extra_ok !== true && <Button variant={row.undecided ? 'primary' : 'secondary'} disabled={decide.isPending} onClick={() => decide.mutate({ extra_ok: true })}>{t('hr.time.keepExtra', { time })}</Button>}
                {waits && row.extra_ok !== false && <Button aria-expanded={step === 'refuse'} onClick={() => go('refuse')}>{t('hr.time.dropExtra', { time })}</Button>}
                {row.early > 0 && <Button disabled={decide.isPending} onClick={() => decide.mutate({ early_ok: !row.early_ok })}>{t(row.early_ok ? 'hr.time.dropEarly' : 'hr.time.keepEarly', { time: duration(row.early) })}</Button>}
                {canCorrect && row.over && row.entries.length === 0 && row.shifts.length > 0 && !row.away && <Button aria-expanded={step === 'planned'} onClick={() => go('planned')}>{t('hr.time.asPlanned')}</Button>}
                {canCorrect && <Button aria-expanded={step === 'correct'} aria-label={t('hr.time.correctOf', { who })} onClick={() => go('correct')}>{t('hr.time.correct')}</Button>}
                {row.worked > 0 && row.over && <Button aria-expanded={step === 'pause'} onClick={() => go('pause')}>{t('hr.time.pause')}</Button>}
                {disputed && <Button aria-expanded={step === 'keep'} onClick={() => go('keep')}>{t('hr.time.maintain')}</Button>}
                {row.over && row.status === 'ouverte' && complete && !row.undecided && <Button variant="primary" aria-label={t('hr.time.validateOf', { who })} disabled={busy} onClick={onValidate}>{t('hr.time.validate')}</Button>}
              </div>
              {!complete && row.status === 'ouverte' && <p className="text-sm text-red-700">{t('hr.time.incomplete')}</p>}
              {step === '' && <ErrorMessage error={decide.error} />}
              {step === 'refuse' && <Form submit={t('hr.time.dropExtra', { time })} pending={decide.isPending} error={decide.error} onSubmit={(v) => decide.mutate({ extra_ok: false, note: v.note })}><Field name="note" label={t('hr.time.reasonRead')} maxLength={300} required /></Form>}
              {step === 'pause' && (
                <Form submit={t('hr.save')} pending={decide.isPending} error={decide.error} onSubmit={(v) => decide.mutate({ break_minutes: Number(v.break_minutes), note: v.note })}>
                  <Field name="break_minutes" type="number" min={0} max={720} label={t('hr.planning.break')} defaultValue={row.rest} required />
                  <Field name="note" label={t('hr.time.reasonRead')} maxLength={300} defaultValue={row.note} required />
                </Form>
              )}
              {step === 'planned' && <Form submit={t('hr.time.asPlanned')} pending={planned.isPending} error={planned.error} onSubmit={planned.mutate}><Field name="reason" label={t('hr.time.reasonRead')} maxLength={300} required /></Form>}
              {step === 'keep' && <Form submit={t('hr.time.maintain')} pending={keep.isPending} error={keep.error} onSubmit={keep.mutate}><Field name="answer" label={t('hr.time.answerRead')} maxLength={300} required /></Form>}
              {step === 'correct' && <Correct row={row} onDone={close} />}
            </>
          )}
        </div>
      )}
    </li>
  )
}

/** Ajoute, remplace ou écarte un pointage : une nouvelle ligne avec un motif, jamais un effacement. */
function Correct({ row, onDone }: { row: Sheet; onDone: () => void }) {
  const { t } = useTranslation()
  const live = row.entries.filter((e) => !e.replaced)
  const [target, setTarget] = useState('')
  const [drop, setDrop] = useState(false)
  const old = live.find((e) => e.id === target)
  const save = useOrgMutation<Sheet, Record<string, string>>((v) => ({
    path: 'hr/time-entries', here: true,
    body: { ...sheetKey(row), reason: v.reason, replaces_id: target || null, ...(drop && old ? { kind: 'annulation' } : { kind: v.kind, time: v.time, next_day: v.next_day === 'on' }) },
  }), onDone)
  return (
    <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={save.mutate}>
      <Select label={t('hr.time.what')} value={target} onChange={(e) => { setTarget(e.target.value); setDrop(false) }}>
        <option value="">{t('hr.time.add')}</option>
        {live.map((e) => <option key={e.id} value={e.id}>{t('hr.time.change', { entry: `${t(`hr.time.kinds.${e.kind}`)} ${e.time}` })}</option>)}
      </Select>
      {old && <label className="flex items-center gap-2"><input type="checkbox" checked={drop} onChange={(e) => setDrop(e.target.checked)} />{t('hr.time.drop')}</label>}
      {!(drop && old) && (
        <div key={target} className="flex flex-wrap items-end gap-3">
          <Select name="kind" label={t('hr.time.kind')} defaultValue={old?.kind ?? 'depart'}>
            {(['arrivee', 'pause', 'reprise', 'depart'] as const).map((k) => <option key={k} value={k}>{t(`hr.time.kinds.${k}`)}</option>)}
          </Select>
          <Field name="time" type="time" label={t('hr.time.time')} defaultValue={old?.time} required />
          <label className="flex items-center gap-2 pb-2"><input name="next_day" type="checkbox" defaultChecked={old?.next_day} />{t('hr.time.isNextDay')}</label>
        </div>
      )}
      <Field name="reason" label={t('hr.time.reasonRead')} maxLength={300} required />
    </Form>
  )
}

/** Total de la semaine par personne, validé et encore à valider. */
function Totals({ rows }: { rows: Sheet[] }) {
  const { t } = useTranslation()
  const people = [...new Map(rows.map((r) => [r.employee_id, r.employee])).entries()]
  if (people.length === 0) return null
  const sum = (id: string, done: boolean) => rows.filter((r) => r.employee_id === id && (r.status === 'validee') === done).reduce((all, r) => all + r.worked, 0)
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.time.totals')}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full max-w-2xl text-sm">
          <thead><tr className="text-left"><th scope="col" className="py-1">{t('hr.employee')}</th><th scope="col" className="text-right">{t('hr.time.validated')}</th><th scope="col" className="text-right">{t('hr.time.waiting')}</th></tr></thead>
          <tbody>{people.map(([id, name]) => <tr key={id} className="border-t tabular-nums"><th scope="row" className="py-1.5 text-left font-normal">{name}</th><td className="text-right">{duration(sum(id, true))}</td><td className="text-right">{duration(sum(id, false))}</td></tr>)}</tbody>
        </table>
      </div>
    </section>
  )
}

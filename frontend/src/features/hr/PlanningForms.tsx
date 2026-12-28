import { useState, type SubmitEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { LEVEL_TONES, dayName, patternText, type Board, type Option, type Pattern, type PlanningCheck } from './model'

/** Créneau à créer, ou existant quand `shift` est donné. */
export type Slot = {
  shift?: string; day: string; employee_id: string; position_id: string; pattern_id?: string
  starts?: string; ends?: string; break_minutes?: number; letter?: string
}

/** Le formulaire s'ouvre sous la grille : on y amène la personne. */
const reveal = (section: HTMLElement | null) => section?.scrollIntoView?.({ block: 'nearest' })

const dayLabel = (day: string) => showDates(`${dayName(day)} ${day}`)

function People({ board, vacant, ...props }: { board: Board; vacant?: boolean; value: string; onChange: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={t('hr.employee')} name="employee_id" required={!vacant} value={props.value} onChange={(e) => props.onChange(e.target.value)}>
      <option value="">{t(vacant ? 'hr.planning.vacant' : 'hr.choose')}</option>
      {board.people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      {board.others.length > 0 && (
        <optgroup label={t('hr.planning.others')}>{board.others.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.department}</option>)}</optgroup>
      )}
    </Select>
  )
}

/** La fonction suit la personne choisie, sans empêcher d'en prendre une autre. */
function usePerson(board: Board, employee: string, position: string) {
  const [who, setWho] = useState(employee)
  const [job, setJob] = useState(position)
  const pick = (id: string) => {
    setWho(id)
    const found = [...board.people, ...board.others].find((p) => p.id === id)?.position_id
    if (found) setJob(found)
  }
  return { who, job, pick, setJob }
}

export function ShiftForm({ slot, board, days, patterns, positions, onClose }: { slot: Slot; board: Board; days: string[]; patterns: Pattern[]; positions: Option[]; onClose: () => void }) {
  const { t } = useTranslation()
  const { who, job, pick, setJob } = usePerson(board, slot.employee_id, slot.position_id)
  const [pattern, setPattern] = useState(slot.pattern_id ?? '')
  const save = useOrgMutation<Board, Record<string, string>>((v) => ({
    path: slot.shift ? `hr/shifts/${slot.shift}` : `hr/schedules/${board.shown?.id}/shifts`, method: slot.shift ? 'PATCH' : 'POST', here: true,
    body: {
      employee_id: who || null, position_id: job, day: v.day,
      ...(pattern ? { pattern_id: pattern } : { starts: v.starts, ends: v.ends, break_minutes: Number(v.break_minutes || 0), letter: v.letter }),
    },
  }), onClose)
  const remove = useOrgMutation<void>(() => ({ path: `hr/shifts/${slot.shift}`, method: 'DELETE', here: true }), onClose)
  return (
    <section ref={reveal} aria-label={t(slot.shift ? 'hr.planning.editShift' : 'hr.planning.newShift')} className="space-y-3">
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{t(slot.shift ? 'hr.planning.editShift' : 'hr.planning.newShift')}</CardTitle>
      <Form onSubmit={(v) => save.mutate(v)} pending={save.isPending} error={save.error ?? remove.error} submit={t('hr.save')}>
        <People board={board} vacant value={who} onChange={pick} />
        <Select label={t('hr.position')} name="position_id" required value={job} onChange={(e) => setJob(e.target.value)}>
          <option value="">{t('hr.choose')}</option>
          {positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        <Select label={t('hr.planning.day')} name="day" defaultValue={slot.day}>
          {days.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
        </Select>
        {!slot.shift && patterns.length > 0 && (
          <Select label={t('hr.planning.pattern')} value={pattern} onChange={(e) => setPattern(e.target.value)}>
            <option value="">{t('hr.planning.freeHours')}</option>
            {patterns.map((p) => <option key={p.id} value={p.id}>{patternText(p)}</option>)}
          </Select>
        )}
        {!pattern && (
          <>
            <Field type="time" name="starts" label={t('hr.planning.starts')} required defaultValue={slot.starts} />
            <Field type="time" name="ends" label={t('hr.planning.ends')} required defaultValue={slot.ends} />
            <Field type="number" name="break_minutes" label={t('hr.planning.break')} min={0} max={720} defaultValue={slot.break_minutes ?? 0} />
            <Field name="letter" label={t('hr.planning.letterOptional')} maxLength={3} defaultValue={slot.letter} />
          </>
        )}
      </Form>
      {slot.shift && <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(undefined)}>{t('hr.planning.removeShift')}</Button>}
    </section>
  )
}

/** Cycle « jours travaillés, jours de repos », sur plusieurs semaines (4.3). */
export function FillForm({ board, patterns, positions, onClose }: { board: Board; patterns: Pattern[]; positions: Option[]; onClose: () => void }) {
  const { t } = useTranslation()
  const { who, job, pick, setJob } = usePerson(board, '', '')
  const fill = useOrgMutation<{ placed: number; skipped: number }, Record<string, string>>((v) => ({
    path: 'hr/shifts/fill', here: true,
    body: { ...v, department_id: board.department_id, work_days: Number(v.work_days), rest_days: Number(v.rest_days) },
  }))
  return (
    <section ref={reveal} aria-label={t('hr.planning.fill')} className="space-y-3">
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{t('hr.planning.fill')}</CardTitle>
      {patterns.length === 0 ? <p>{t('hr.planning.noPattern')}</p> : (
        <>
          <p className="text-sm text-neutral-600">{t('hr.planning.fillHelp')}</p>
          <Form onSubmit={(v) => fill.mutate(v)} pending={fill.isPending} error={fill.error} submit={t('hr.planning.fillNow')}>
            <People board={board} value={who} onChange={pick} />
            <Select label={t('hr.position')} name="position_id" required value={job} onChange={(e) => setJob(e.target.value)}>
              <option value="">{t('hr.choose')}</option>
              {positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            <Select label={t('hr.planning.pattern')} name="pattern_id" required>
              {patterns.map((p) => <option key={p.id} value={p.id}>{patternText(p)}</option>)}
            </Select>
            <Field type="date" name="first_day" label={t('hr.startsOn')} required defaultValue={board.week} />
            <Field type="date" name="until" label={t('hr.planning.until')} required min={board.week} />
            <Field type="number" name="work_days" label={t('hr.planning.workDays')} required min={1} max={14} />
            <Field type="number" name="rest_days" label={t('hr.planning.restDays')} required min={0} max={14} />
          </Form>
          {fill.data && <p role="status">{t('hr.planning.filled', { count: fill.data.placed })} {fill.data.skipped > 0 && t('hr.planning.skipped', { count: fill.data.skipped })}</p>}
        </>
      )}
    </section>
  )
}

type Need = { key: string; starts: string; ends: string; position_id: string; required: string }

/** Combien de personnes, à quelles heures : saisi jour par jour, recopiable sur la semaine. */
export function NeedsForm({ board, days, positions, onClose }: { board: Board; days: string[]; positions: Option[]; onClose: () => void }) {
  const { t } = useTranslation()
  const read = (d: string): Need[] => board.needs.filter((n) => n.day === d).map((n) => ({ key: n.id, starts: n.starts, ends: n.ends, position_id: n.position_id ?? '', required: String(n.required) }))
  const [day, setDay] = useState(days[0])
  const [rows, setRows] = useState(() => read(days[0]))
  const [saved, setSaved] = useState(false)
  const save = useOrgMutation<void, string[]>((chosen) => ({
    path: 'hr/staffing-needs', method: 'PUT', here: true,
    body: { department_id: board.department_id, days: chosen, needs: rows.map((n) => ({ starts: n.starts, ends: n.ends, position_id: n.position_id || null, required: Number(n.required) })) },
  }), () => setSaved(true))
  const change = (key: string, part: Partial<Need>) => { setSaved(false); setRows(rows.map((n) => (n.key === key ? { ...n, ...part } : n))) }
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const button = event.nativeEvent.submitter as HTMLButtonElement | null
    setSaved(false)
    save.mutate(button?.value === 'week' ? days : [day])
  }
  return (
    <section ref={reveal} aria-label={t('hr.planning.needs')} className="space-y-3">
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{t('hr.planning.needs')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.planning.needsHelp')}</p>
      <form className="space-y-4" onSubmit={submit}>
        <div className="max-w-sm">
          <Select label={t('hr.planning.day')} value={day} onChange={(e) => { setDay(e.target.value); setRows(read(e.target.value)); setSaved(false) }}>
            {days.map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}
          </Select>
        </div>
        {rows.map((n) => (
          <div key={n.key} className="flex flex-wrap items-end gap-3">
            <Field type="time" label={t('hr.planning.starts')} required value={n.starts} onChange={(e) => change(n.key, { starts: e.target.value })} />
            <Field type="time" label={t('hr.planning.ends')} required value={n.ends} onChange={(e) => change(n.key, { ends: e.target.value })} />
            <Select label={t('hr.position')} value={n.position_id} onChange={(e) => change(n.key, { position_id: e.target.value })}>
              <option value="">{t('hr.planning.anyPosition')}</option>
              {positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            <Field type="number" label={t('hr.planning.required')} required min={1} max={500} value={n.required} onChange={(e) => change(n.key, { required: e.target.value })} />
            <Button onClick={() => { setSaved(false); setRows(rows.filter((r) => r.key !== n.key)) }}>{t('hr.planning.removeNeed')}</Button>
          </div>
        ))}
        <Button onClick={() => { setSaved(false); setRows([...rows, { key: crypto.randomUUID(), starts: '', ends: '', position_id: '', required: '1' }]) }}>{t('hr.planning.addNeed')}</Button>
        <ErrorMessage error={save.error} />
        {saved && <p role="status">{t('hr.planning.needsSaved')}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" value="day" disabled={save.isPending}>{t('hr.planning.saveDay')}</Button>
          <Button type="submit" value="week" variant="secondary" disabled={save.isPending}>{t('hr.planning.saveWeek')}</Button>
        </div>
      </form>
    </section>
  )
}

/** Ce qui bloque, ce qui se justifie, ce qui s'annonce ; puis la publication (4.5). */
export function PublishPanel({ board, check, error, onDone }: { board: Board; check?: PlanningCheck; error: unknown; onDone: () => void }) {
  const { t } = useTranslation()
  const shown = board.shown!
  const publish = useOrgMutation<Board, Record<string, string>>((v) => ({ path: `hr/schedules/${shown.id}/publish`, here: true, body: { version: shown.version, override_reason: v.override_reason ?? '' } }), onDone)
  if (!check) return <section>{error ? <ErrorMessage error={error} /> : <Loading />}</section>
  const alerts = check.issues.some((i) => i.level === 'alerte')
  const refusal = check.issues.some((i) => i.level === 'blocage') ? 'hr.planning.blocked' : alerts && !check.can_override ? 'hr.planning.noOverride' : null
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.planning.checks')}</CardTitle>
      {check.issues.length === 0 && <p>{t('hr.planning.noIssue')}</p>}
      <ul className="space-y-2">
        {check.issues.map((i, n) => <li key={n} className="flex flex-wrap items-baseline gap-2"><Badge tone={LEVEL_TONES[i.level]}>{t(`hr.planning.levels.${i.level}`)}</Badge><span className="min-w-0 flex-1">{showDates(i.message)}</span></li>)}
      </ul>
      {board.can_publish && board.shifts.length === 0 && board.versions.length === 1 && <p>{t('hr.planning.empty')}</p>}
      {board.can_publish && refusal && <p className="font-semibold">{t(refusal)}</p>}
      {board.can_publish && !refusal && (board.shifts.length > 0 || board.versions.length > 1) && (
        <Form onSubmit={(v) => publish.mutate(v)} pending={publish.isPending} error={publish.error} submit={t('hr.planning.publish')}>
          {alerts && <Field name="override_reason" label={t('hr.planning.overrideReason')} required maxLength={300} />}
          <p className="text-sm text-neutral-600">{t('hr.planning.publishHelp')}</p>
        </Form>
      )}
    </section>
  )
}

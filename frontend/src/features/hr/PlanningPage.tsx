import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { addDays, duration, monday } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { cn } from '@/lib/utils'
import { SCHEDULE_TONES, dayName, hours, isoToday, patternText, type Board, type Loan, type PlanningCheck, type PlanningOptions, type PlanningPerson, type Shift } from './model'
import { FillForm, NeedsForm, PublishPanel, ShiftForm, type Slot } from './PlanningForms'
import { HrPage } from './shared'
import { Proposals } from './Staffing'
import { SwapsToApprove } from './Swaps'

/** E220 : la semaine d'un service, du brouillon à la publication. */
export function StaffPlanningPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const options = useHereQuery<PlanningOptions>('hr/shift-options')
  const week = monday(params.get('semaine') ?? isoToday())
  const list = options.data?.departments ?? []
  const chosen = list.find((d) => d.id === params.get('service')) ?? list[0]
  const go = (values: { semaine?: string; service?: string }) =>
    setParams({ semaine: week, ...(chosen && { service: chosen.id }), ...values }, { replace: true })
  const several = new Set(list.map((d) => d.establishment_id)).size > 1
  return (
    <HrPage wide title={t('menu.hr.planning')} subtitle={showDates(t('hr.planning.weekOf', { week }))} loading={options.isPending} error={options.error}
      actions={(
        <>
          <Button onClick={() => go({ semaine: addDays(week, -7) })}>{t('common.previous')}</Button>
          <Button onClick={() => go({ semaine: monday(isoToday()) })}>{t('hr.planning.thisWeek')}</Button>
          <Button onClick={() => go({ semaine: addDays(week, 7) })}>{t('common.next')}</Button>
        </>
      )}>
      {canHere('shift.plan') && <Loans />}
      {canHere('shift.publish') && <SwapsToApprove />}
      {!chosen && <p>{t('hr.planning.noDepartment')}</p>}
      {chosen && (
        <>
          {list.length > 1 && (
            <div className="max-w-sm">
              <Select label={t('hr.department')} value={chosen.id} onChange={(e) => go({ service: e.target.value })}>
                {list.map((d) => <option key={d.id} value={d.id}>{several ? `${d.name} (${d.establishment})` : d.name}</option>)}
              </Select>
            </div>
          )}
          <Week key={`${chosen.id}|${week}`} department={chosen.id} week={week} options={options.data!} />
        </>
      )}
    </HrPage>
  )
}

type Panel = Slot | 'fill' | 'needs' | 'proposals' | null

function Week({ department, week, options }: { department: string; week: string; options: PlanningOptions }) {
  const { t } = useTranslation()
  const [version, setVersion] = useState('')
  const [panel, setPanel] = useState<Panel>(null)
  const [pattern, setPattern] = useState('')
  const [dropping, setDropping] = useState(false)
  const found = useHereQuery<Board>(`hr/schedules?department=${department}&week=${week}${version && `&schedule=${version}`}`)
  const board = found.data
  const shown = board?.shown
  const editing = !!board?.can_plan && shown?.status === 'brouillon'
  const check = useHereQuery<PlanningCheck>(`hr/schedules/${shown?.id}/check`, shown?.status === 'brouillon')
  const prepare = useOrgMutation<Board, string | null>((from) => ({ path: 'hr/schedules', here: true, body: { department_id: department, week, copy_from: from } }), () => setVersion(''))
  const discard = useOrgMutation<void>(() => ({ path: `hr/schedules/${shown?.id}?version=${shown?.version}`, method: 'DELETE', here: true }), () => { setDropping(false); setPanel(null); setVersion('') })
  const place = useOrgMutation<Board, Record<string, unknown>>((body) => ({ path: `hr/schedules/${shown?.id}/shifts`, here: true, body }))
  if (found.isPending) return <Loading />
  if (!board) return <ErrorMessage error={found.error} />
  const patterns = options.patterns.filter((p) => p.status === 'actif' && p.establishment_id === options.departments.find((d) => d.id === department)?.establishment_id)
  const days = Array.from({ length: 7 }, (_, i) => addDays(week, i))
  const drafted = board.versions.some((v) => v.status === 'brouillon')

  /** Avec un horaire type choisi, un clic suffit ; sinon le formulaire s'ouvre. */
  function pick(person: PlanningPerson | null, day: string) {
    const position = person ? person.position_id : null
    if (pattern && position) place.mutate({ employee_id: person?.id, position_id: position, day, pattern_id: pattern })
    else setPanel({ day, employee_id: person?.id ?? '', position_id: position ?? '', pattern_id: pattern })
  }

  return (
    <>
      <section className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          {shown
            ? <><Badge tone={SCHEDULE_TONES[shown.status]}>{t(`hr.planning.statuses.${shown.status}`)}</Badge><span>{t('hr.planning.version', { number: shown.number })}</span></>
            : <span>{t('hr.planning.nothing')}</span>}
          {shown?.published_at && <span className="text-sm text-neutral-600">{t('hr.planning.publishedBy', { name: shown.published_by, date: new Date(shown.published_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' }) })}</span>}
          {board.can_plan && !drafted && <Button variant="primary" disabled={prepare.isPending} onClick={() => prepare.mutate(null)}>{t(shown ? 'hr.planning.change' : 'hr.planning.prepare')}</Button>}
          {board.can_plan && !shown && <Button disabled={prepare.isPending} onClick={() => prepare.mutate(addDays(week, -7))}>{t('hr.planning.copyLast')}</Button>}
          {shown && <DownloadButton path={`hr/schedules/${shown.id}/document`} label={t('hr.planning.print')} />}
          {editing && !dropping && <Button onClick={() => setDropping(true)}>{t('hr.planning.discard')}</Button>}
        </div>
        {shown?.override_reason && <p className="text-sm">{t('hr.planning.overridden', { reason: shown.override_reason })}</p>}
        {dropping && (
          <div className="flex flex-wrap items-center gap-3 rounded border border-amber-400 bg-amber-50 p-3">
            <p>{t('hr.planning.discardConfirm')}</p>
            <Button variant="danger" disabled={discard.isPending} onClick={() => discard.mutate(undefined)}>{t('hr.planning.discard')}</Button>
            <Button onClick={() => setDropping(false)}>{t('common.cancel')}</Button>
          </div>
        )}
        {board.versions.length > 1 && (
          <div className="max-w-sm">
            <Select label={t('hr.planning.versions')} value={shown?.id ?? ''} onChange={(e) => { setVersion(e.target.value); setPanel(null) }}>
              {board.versions.map((v) => <option key={v.id} value={v.id}>{t('hr.planning.version', { number: v.number })} · {t(`hr.planning.statuses.${v.status}`)}</option>)}
            </Select>
          </div>
        )}
        <ErrorMessage error={prepare.error ?? discard.error ?? place.error} />
        {board.unseen.length > 0 && (
          <div className="rounded border border-amber-400 bg-amber-50 p-3">
            <p className="font-semibold">{t('hr.planning.unseen')}</p>
            <ul>{board.unseen.map((n) => <li key={n.employee}>{n.employee}{!n.has_account && ` · ${t('hr.planning.tellInPerson')}`}</li>)}</ul>
          </div>
        )}
      </section>
      {shown && (
        <section className="space-y-4">
          {editing && (
            <div className="flex flex-wrap items-end gap-3">
              <Select label={t('hr.planning.toPlace')} value={pattern} onChange={(e) => setPattern(e.target.value)}>
                <option value="">{t('hr.planning.freeHours')}</option>
                {patterns.map((p) => <option key={p.id} value={p.id}>{patternText(p)}</option>)}
              </Select>
              <Button onClick={() => setPanel('fill')}>{t('hr.planning.fill')}</Button>
              <Button onClick={() => setPanel('needs')}>{t('hr.planning.needs')}</Button>
              <Button onClick={() => setPanel('proposals')}>{t('hr.staffing.proposals')}</Button>
            </div>
          )}
          {editing && <p className="text-sm text-neutral-600">{t('hr.planning.placeHelp')}</p>}
          <Grid board={board} days={days} issues={check.data} editing={editing} busy={place.isPending} onAdd={pick}
            onOpen={(shift) => setPanel({ ...shift, employee_id: shift.employee_id ?? '', shift: shift.id })} />
        </section>
      )}
      {editing && panel === 'fill' && <FillForm board={board} patterns={patterns} positions={options.positions} onClose={() => setPanel(null)} />}
      {editing && panel === 'needs' && <NeedsForm board={board} days={days} positions={options.positions} onClose={() => setPanel(null)} />}
      {editing && panel === 'proposals' && <Proposals department={department} week={week} onClose={() => setPanel(null)} />}
      {editing && panel && typeof panel === 'object' && (
        <ShiftForm key={panel.shift ?? `${panel.employee_id}|${panel.day}`} slot={panel} board={board} days={days} patterns={patterns} positions={options.positions} onClose={() => setPanel(null)} />
      )}
      {shown?.status === 'brouillon' && <PublishPanel board={board} check={check.data} error={check.error} onDone={() => { setPanel(null); setVersion('') }} />}
    </>
  )
}

/** Lettre et heures toujours écrites : la couleur ne fait que souligner un problème (12.3). */
function Grid({ board, days, issues, editing, busy, onAdd, onOpen }: {
  board: Board; days: string[]; issues?: PlanningCheck; editing: boolean; busy: boolean
  onAdd: (person: PlanningPerson | null, day: string) => void; onOpen: (shift: Shift) => void
}) {
  const { t } = useTranslation()
  const today = isoToday()
  const at = (person: string | null, day: string) => board.shifts.filter((s) => s.employee_id === person && s.day === day)
  const open = editing || board.shifts.some((s) => !s.employee_id)
  const flaw = (shift: Shift) => issues?.issues.find((i) => i.level !== 'avertissement' && i.employee_id === shift.employee_id && i.day === shift.day)
  /** La fonction ne s'écrit que si elle n'est pas celle de la personne. */
  const chip = (shift: Shift, usual?: string | null) => {
    const text = (
      <>
        <span className="block whitespace-nowrap">{shift.letter && <strong>{shift.letter} </strong>}{hours(shift)}{flaw(shift) && <strong aria-label={t('hr.planning.toCheck')}> !</strong>}</span>
        {shift.position_id !== usual && <span className="block text-xs text-neutral-600">{shift.position}</span>}
        {shift.waits_agreement && <span className="block text-xs font-semibold">{t('hr.planning.waits')}</span>}
      </>
    )
    const look = cn('block w-full rounded border-l-4 bg-white px-2 py-1 text-left text-sm shadow-card', { blocage: 'border-red-600', alerte: 'border-amber-500', avertissement: '' }[flaw(shift)?.level ?? 'avertissement'] || 'border-brand-300')
    return editing
      ? <button key={shift.id} type="button" className={look} onClick={() => onOpen(shift)}>{text}</button>
      : <div key={shift.id} className={look}>{text}</div>
  }
  const cell = (person: PlanningPerson | null, day: string) => {
    const away = person?.away.includes(day)
    return (
      <>
        {at(person?.id ?? null, day).map((s) => chip(s, person?.position_id))}
        {away && <span className="block text-sm text-neutral-600">{t('hr.planning.away')}</span>}
        {editing && !away && (
          <button type="button" disabled={busy} className="block w-full rounded border border-dashed border-neutral-300 py-1 text-sm text-neutral-600 hover:bg-neutral-50"
            aria-label={showDates(t('hr.planning.addFor', { name: person?.name ?? t('hr.planning.vacant'), day: `${dayName(day)} ${day}` }))} onClick={() => onAdd(person, day)}>+</button>
        )}
      </>
    )
  }
  const needs = (day: string) => board.needs.filter((n) => n.day === day).map((n) => (
    <p key={n.id} className="text-sm">{hours(n)} {n.position}{n.source && ` (${t('hr.staffing.computed')})`} <Badge tone={n.covered < n.required ? 'warning' : 'good'}>{t(n.covered < n.required ? 'hr.planning.short' : 'hr.planning.covered', { covered: n.covered, required: n.required })}</Badge></p>
  ))
  if (board.people.length === 0 && !open) return <p>{t('hr.planning.nobody')}</p>
  return (
    <>
      <div className="hidden overflow-x-auto md:block">
        <table className="w-full min-w-[72rem] table-fixed border-collapse">
          <thead>
            <tr>
              <th scope="col" className="w-44 p-2 text-left">{t('hr.employee')}</th>
              {days.map((d) => <th key={d} scope="col" className={cn('p-2 text-left text-sm', d === today && 'bg-brand-100')}>{dayName(d)}<br /><span className="font-normal">{showDates(d)}</span></th>)}
            </tr>
          </thead>
          <tbody>
            {board.people.map((p) => (
              <tr key={p.id} className="border-t border-neutral-200 align-top">
                <th scope="row" className="p-2 text-left font-semibold">
                  {p.name}
                  <span className="block text-sm font-normal text-neutral-600">{p.position}{p.department && ` · ${p.department}`}</span>
                  {p.minutes > 0 && <span className="block text-sm font-normal text-neutral-600">{duration(p.minutes)}</span>}
                </th>
                {days.map((d) => <td key={d} className="space-y-1 border-l border-neutral-200 p-2">{cell(p, d)}</td>)}
              </tr>
            ))}
            {open && (
              <tr className="border-t border-neutral-200 align-top">
                <th scope="row" className="p-2 text-left font-semibold">{t('hr.planning.vacant')}</th>
                {days.map((d) => <td key={d} className="space-y-1 border-l border-neutral-200 p-2">{cell(null, d)}</td>)}
              </tr>
            )}
            {board.needs.length > 0 && (
              <tr className="border-t border-neutral-200 align-top">
                <th scope="row" className="p-2 text-left font-semibold">{t('hr.planning.needs')}</th>
                {days.map((d) => <td key={d} className="space-y-1 border-l border-neutral-200 p-2">{needs(d)}</td>)}
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {/* Au téléphone, la même semaine se lit jour par jour. */}
      <ul className="space-y-4 md:hidden">
        {days.map((d) => (
          <li key={d} className="space-y-2">
            <h3 className="font-semibold">{dayName(d)} {showDates(d)}</h3>
            {needs(d)}
            {[...board.people, null].filter((p) => (p ? editing || at(p.id, d).length > 0 : at(null, d).length > 0 || editing)).map((p) => (
              <div key={p?.id ?? ''} className="grid grid-cols-[8rem_minmax(0,1fr)] gap-2"><span>{p?.name ?? t('hr.planning.vacant')}</span><div className="space-y-1">{cell(p, d)}</div></div>
            ))}
          </li>
        ))}
      </ul>
    </>
  )
}

/** Un autre service demande quelqu'un d'ici : son chef répond (4.7). */
function Loans() {
  const { t } = useTranslation()
  const list = useHereQuery<Loan[]>('hr/loans')
  const answer = useOrgMutation<void, { id: string; accepted: boolean }>(({ id, accepted }) => ({ path: `hr/loans/${id}`, here: true, body: { accepted } }))
  if (!list.data?.length) return <ErrorMessage error={list.error} />
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.planning.loans')}</CardTitle>
      <ErrorMessage error={answer.error} />
      <ul className="divide-y">
        {list.data.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <p><strong>{row.employee}</strong> · {row.department} ({row.establishment}), {row.position}<br />{dayName(row.day)} {showDates(row.day)}, {hours(row)}</p>
            <span className="flex gap-2">
              <Button aria-label={t('hr.planning.lendNamed', { name: row.employee })} variant="primary" disabled={answer.isPending} onClick={() => answer.mutate({ id: row.id, accepted: true })}>{t('hr.planning.lend')}</Button>
              <Button aria-label={t('hr.planning.keepNamed', { name: row.employee })} disabled={answer.isPending} onClick={() => answer.mutate({ id: row.id, accepted: false })}>{t('hr.planning.keep')}</Button>
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

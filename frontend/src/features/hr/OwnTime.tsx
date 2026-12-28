import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { addDays, duration, monday } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { OwnHours } from './HoursTable'
import { SHEET_TONES, dayName, type OwnTime, type Sheet } from './model'
import { SheetEntries, SheetMarks } from './SheetDetail'

/** Ses heures jour par jour, avec chaque correction ; une journée validée se conteste ici. */
export function OwnTimeSection({ today }: { today: string }) {
  const { t } = useTranslation()
  const [week, setWeek] = useState(monday(today))
  const [coding, setCoding] = useState(false)
  const found = useOrgQuery<OwnTime>(`hr/me/timesheets?week=${week}`)
  const mine = found.data
  return (
    <section className="space-y-3">
      <CardTitle action={(
        <span className="flex gap-2">
          <Button aria-label={t('hr.time.previousWeek')} onClick={() => setWeek(addDays(week, -7))}>{t('common.previous')}</Button>
          <Button aria-label={t('hr.time.nextWeek')} disabled={addDays(week, 7) > today} onClick={() => setWeek(addDays(week, 7))}>{t('common.next')}</Button>
        </span>
      )}>{showDates(t('hr.time.mine', { week }))}</CardTitle>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {mine && (
        <>
          <p>{mine.rows.length === 0 ? t('hr.time.nothing') : t('hr.time.kept', { time: duration(mine.rows.reduce((sum, r) => sum + r.worked, 0)) })}</p>
          <ul className="divide-y">{mine.rows.map((row) => <Mine key={row.day + row.department_id} row={row} />)}</ul>
          {mine.hours && <OwnHours person={mine.hours} rates={mine.rates} />}
          <div className="space-y-3 border-t pt-3">
            <p>{t(`hr.code.mine.${mine.code}`)}</p>
            <Button aria-expanded={coding} onClick={() => setCoding(!coding)}>{t(coding ? 'common.cancel' : mine.code === 'aucun' ? 'hr.code.choose' : 'hr.code.change')}</Button>
            {coding && <CodeForm onDone={() => setCoding(false)} />}
          </div>
        </>
      )}
    </section>
  )
}

function Mine({ row }: { row: Sheet }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [asking, setAsking] = useState(false)
  const send = useOrgMutation<void, Record<string, string>>((v) => ({ path: 'hr/me/timesheets/dispute', body: { department_id: row.department_id, day: row.day, ...v } }), () => setAsking(false))
  const day = showDates(`${dayName(row.day)} ${row.day}`)
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p><strong>{day}</strong> · {duration(row.worked)}<br /><span className="text-sm text-neutral-600">{row.department}</span></p>
        <span className="flex flex-wrap items-center gap-2">
          <SheetMarks row={row} />
          <Badge tone={SHEET_TONES[row.status]}>{t(`hr.time.statuses.${row.status}`)}</Badge>
          <Button aria-expanded={open} aria-label={t('hr.time.detailOf', { who: day })} onClick={() => setOpen(!open)}>{t(open ? 'hr.time.hide' : 'hr.time.detail')}</Button>
        </span>
      </div>
      {open && (
        <>
          <SheetEntries row={row} />
          {row.status === 'validee' && row.dispute_round < 2 && <Button aria-expanded={asking} onClick={() => setAsking(!asking)}>{t(asking ? 'common.cancel' : 'hr.time.dispute')}</Button>}
          {asking && <Form submit={t('hr.time.sendDispute')} pending={send.isPending} error={send.error} onSubmit={send.mutate}><Field name="note" label={t('hr.time.disputeNote')} maxLength={300} required /></Form>}
        </>
      )}
    </li>
  )
}

function CodeForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<void, Record<string, string>>((body) => ({ path: 'hr/me/clock-code', body }), onDone)
  return (
    <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={save.mutate}>
      <Field name="code" type="password" inputMode="numeric" autoComplete="off" pattern="[0-9]{4,8}" minLength={4} maxLength={8} label={t('hr.clock.newCode')} required />
      <Field name="password" type="password" autoComplete="current-password" label={t('hr.code.password')} required />
    </Form>
  )
}

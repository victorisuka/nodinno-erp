import { useTranslation } from 'react-i18next'
import { Badge, CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { duration } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { PRESENCE_TONES, dayName, hours, type AttendanceBoard } from './model'
import { HrPage } from './shared'

const COUNTED = ['present', 'en_pause', 'en_retard', 'attendu', 'non_venu', 'absent'] as const

/** E223 : qui est là, qui manque ; se relit seul chaque minute. */
export function AttendancePage() {
  const { t } = useTranslation()
  const found = useHereQuery<AttendanceBoard>('hr/attendance/today', true, 60_000)
  const board = found.data
  const people = board?.departments.flatMap((d) => d.people) ?? []
  return (
    <HrPage title={t('menu.hr.attendance')} subtitle={board && showDates(`${dayName(board.day)} ${board.day}, ${board.now}`)} loading={found.isPending} error={found.error}
      actions={<LinkButton to="/feuilles-de-temps">{t('menu.hr.timesheets')}</LinkButton>}>
      {board && (
        <>
          {!board.clocking && <p className="rounded border border-amber-400 bg-amber-50 p-3">{t('hr.today.noTablet')}</p>}
          <section>
            <dl className="flex flex-wrap gap-x-8 gap-y-3">
              {COUNTED.map((state) => (
                <div key={state}><dt className="text-sm text-neutral-600">{t(`hr.today.states.${state}`)}</dt><dd className="text-2xl font-semibold tabular-nums">{people.filter((p) => p.state === state).length}</dd></div>
              ))}
            </dl>
          </section>
          {board.departments.length === 0 && <p>{t('hr.planning.noDepartment')}</p>}
          {board.departments.map((team) => (
            <section key={team.id} className="space-y-3">
              <CardTitle>{team.name}</CardTitle>
              {team.people.length === 0 && <p>{t('hr.today.nobody')}</p>}
              <ul className="divide-y">
                {team.people.map((p) => (
                  <li key={p.employee_id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3">
                    <p><strong>{p.employee}</strong><br /><span className="text-sm text-neutral-600">{p.shifts.length ? p.shifts.map(hours).join(', ') : t('hr.time.noShift')}{p.arrived && ` · ${t('hr.today.arrived', { time: p.arrived })}`}{p.left && ` · ${t('hr.today.left', { time: p.left })}`}</span></p>
                    <p className="flex flex-wrap items-center gap-3">
                      {p.state === 'en_retard' && p.phone && <a className="underline" href={`tel:${p.phone}`}>{p.phone}</a>}
                      {p.late > 0 && <span className="text-sm">{t('hr.today.late', { time: duration(p.late) })}</span>}
                      <Badge tone={PRESENCE_TONES[p.state]}>{t(`hr.today.states.${p.state}`)}</Badge>
                    </p>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </>
      )}
    </HrPage>
  )
}

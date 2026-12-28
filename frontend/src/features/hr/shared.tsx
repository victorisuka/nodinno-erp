import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { CONTRACT_TONES, JOURNEY_TONES, PHASE_TONES, contractPhase, days, phase, type ContractRow, type JourneyRow, type LeaveBalance, type Options, type Place } from './model'

/** Écran des ressources humaines ; sans établissement choisi, il le demande. */
export function HrPage(props: Parameters<typeof AdminPage>[0]) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  if (!establishmentId) return <AdminPage title={props.title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage {...props} />
}

/** « À venir », « En cours » ou « Terminée », avec les dates. */
export function Period({ place }: { place: Place }) {
  const { t } = useTranslation()
  const now = phase(place)
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Badge tone={PHASE_TONES[now]}>{t(`hr.phases.${now}`)}</Badge>
      <span className="text-sm text-neutral-600">
        {showDates(place.ends_on ? t('hr.fromTo', { start: place.starts_on, end: place.ends_on }) : t('hr.since', { start: place.starts_on }))}
      </span>
    </span>
  )
}

/** Services, sous le nom de leur établissement quand il y en a plusieurs. */
export function DepartmentSelect({ options, children, ...props }: Omit<Parameters<typeof Select>[0], 'children'> & { options: Options; children?: ReactNode }) {
  const list = (id: string) => options.departments.filter((d) => d.establishment_id === id).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)
  return (
    <Select {...props}>
      {children}
      {options.establishments.length === 1
        ? list(options.establishments[0].id)
        : options.establishments.map((e) => <optgroup key={e.id} label={e.name}>{list(e.id)}</optgroup>)}
    </Select>
  )
}

export function ContractBadge({ row }: { row: Pick<ContractRow, 'status' | 'signed_on'> }) {
  const { t } = useTranslation()
  const now = contractPhase(row)
  return <Badge tone={CONTRACT_TONES[now]}>{t(`hr.contract.statuses.${now}`)}</Badge>
}

/** Les quatre valeurs d'un compteur ; un compteur jamais ouvert n'occupe pas de place. */
export function Balances({ rows }: { rows: LeaveBalance[] }) {
  const { t } = useTranslation()
  const used = rows.filter((r, i) => i === 0 || [r.earned, r.taken, r.waiting].some((v) => Number(v) !== 0))
  return (
    <div className="space-y-2">
      {used.map((r) => (
        <dl key={r.counter} className="flex flex-wrap items-baseline gap-x-5 gap-y-1 text-sm">
          <dt className="font-semibold">{t(`hr.leave.counters.${r.counter}`)}</dt>
          {(['available', 'earned', 'taken', 'waiting'] as const).map((k) => (
            <div key={k} className="flex gap-1.5"><dt className="text-neutral-600">{t(`hr.leave.values.${k}`)}</dt><dd className={k === 'available' ? 'font-semibold' : ''}>{days(r[k])}</dd></div>
          ))}
        </dl>
      ))}
    </div>
  )
}

/** Une arrivée ou un départ dans une liste. */
export function JourneyLine({ row }: { row: JourneyRow }) {
  const { t } = useTranslation()
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-3">
      <div>
        <p><Link className="font-semibold underline" to={`/arrivees-departs/${row.id}`}>{t(`hr.journeys.of.${row.kind}`, { name: row.employee })}</Link> <Badge tone={JOURNEY_TONES[row.status]}>{t(`hr.journeys.statuses.${row.status}`)}</Badge></p>
        <p className="text-sm text-neutral-600">{showDates(t(`hr.journeys.day.${row.kind}`, { day: row.day }))}</p>
      </div>
      <p className="flex flex-wrap items-center gap-2 text-sm">
        {row.tasks_total > 0 && t('hr.journeys.progress', { done: row.tasks_done, total: row.tasks_total })}
        {row.tasks_late > 0 && ['annonce', 'en_cours'].includes(row.status) && <Badge tone="critical">{t('hr.journeys.late', { count: row.tasks_late })}</Badge>}
      </p>
    </li>
  )
}

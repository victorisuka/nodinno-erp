import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { duration } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { dayName, type HourRates, type PersonHours, type WeekHours } from './model'

const KINDS = ['normal', 'first', 'second', 'rest', 'holiday', 'unsorted', 'night'] as const
type Minutes = PersonHours['totals']
type Day = PersonHours['days'][number]

/** Majoration validée, ou l'absence de règle : jamais un taux supposé. */
function useRate(rates: HourRates) {
  const { t } = useTranslation()
  return (kind: (typeof KINDS)[number]) => {
    if (kind === 'normal' || kind === 'unsorted') return ''
    const rate = rates[kind]
    return rate === null ? t('hr.hours.noRate') : t('hr.hours.rate', { rate })
  }
}

/** Ce qui manque ou dépasse, en mots. */
function Marks({ person }: { person: PersonHours }) {
  const { t } = useTranslation()
  return (
    <>
      {person.over_week && <Badge tone="warning">{t('hr.hours.overWeek')}</Badge>}
      {person.over_year && <Badge tone="warning">{t('hr.hours.overYear')}</Badge>}
      {person.waiting > 0 && <Badge>{t('hr.hours.waiting', { count: person.waiting })}</Badge>}
      {person.outdated > 0 && <Badge tone="warning">{t('hr.hours.outdated', { count: person.outdated })}</Badge>}
    </>
  )
}

const kindsOf = (rows: Minutes[]) => KINDS.filter((kind) => kind === 'normal' || rows.some((r) => r[kind] > 0))

/** Heures validées de la semaine, réparties selon le profil social (5.3). */
export function WeekHoursSection({ query }: { query: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const found = useHereQuery<WeekHours>(`hr/timesheets/hours${query}`)
  const rate = useRate(found.data?.rates ?? { first: null, second: null, rest: null, holiday: null, night: null })
  if (found.isPending) return <Loading />
  if (!found.data) return <ErrorMessage error={found.error} />
  const { people } = found.data
  if (people.length === 0) return null
  const kinds = kindsOf(people.map((p) => p.totals))
  const needed = [...new Set(people.flatMap((p) => p.rules_needed))]
  const shown = people.find((p) => p.employee_id === open)
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.hours.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.hours.help')}</p>
      {needed.length > 0 && <p role="note" className="text-sm text-amber-800">{t('hr.hours.rules', { rules: needed.map((code) => t(`hr.social.rules.${code}`)).join(' ; ') })}</p>}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[36rem] text-sm">
          <thead>
            <tr className="text-left align-bottom">
              <th scope="col" className="py-1">{t('hr.employee')}</th>
              {kinds.map((kind) => <th key={kind} scope="col" className="px-2 text-right">{t(`hr.hours.kinds.${kind}`)}{rate(kind) && <span className="block font-normal text-neutral-600">{rate(kind)}</span>}</th>)}
            </tr>
          </thead>
          <tbody>
            {people.map((p) => (
              <tr key={p.employee_id} className="border-t tabular-nums">
                <th scope="row" className="space-y-1 py-2 text-left font-normal">
                  {p.days.length === 0 ? <span className="block">{p.employee}</span> : (
                    <button type="button" className="block underline" aria-expanded={open === p.employee_id} aria-label={t('hr.hours.detailOf', { name: p.employee })} onClick={() => setOpen(open === p.employee_id ? '' : p.employee_id)}>{p.employee}</button>
                  )}
                  <span className="flex flex-wrap gap-1"><Marks person={p} /></span>
                </th>
                {kinds.map((kind) => <td key={kind} className="whitespace-nowrap px-2 text-right">{p.totals[kind] ? duration(p.totals[kind]) : '–'}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown && (
        <div className="space-y-2 border-l-2 border-neutral-200 pl-4">
          <h3 className="font-medium">{shown.employee}</h3>
          <ul className="divide-y">{shown.days.map((day) => <DayHours key={day.day + day.department_id} person={shown} day={day} />)}</ul>
        </div>
      )}
    </section>
  )
}

function DayHours({ person, day }: { person: PersonHours; day: Day }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const next = !day.rest_day
  const name = showDates(`${dayName(day.day)} ${day.day}`)
  const mark = useOrgMutation<void, { value: boolean | null; note?: string }>((body) => ({
    path: 'hr/timesheets/rest-day', here: true, body: { employee_id: person.employee_id, department_id: day.department_id, day: day.day, ...body },
  }), () => setAsking(false))
  const action = t(next ? 'hr.hours.isRest' : 'hr.hours.notRest')
  return (
    <li className="space-y-2 py-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <DayLine day={day} />
        {!person.own && (
          <span className="flex flex-wrap gap-2">
            <Button aria-expanded={asking} aria-label={t('hr.hours.restOf', { action, day: name })} onClick={() => { mark.reset(); setAsking(!asking) }}>{asking ? t('common.cancel') : action}</Button>
            {day.rest_said !== null && <Button aria-label={t('hr.hours.restOf', { action: t('hr.hours.deduce'), day: name })} disabled={mark.isPending} onClick={() => mark.mutate({ value: null })}>{t('hr.hours.deduce')}</Button>}
          </span>
        )}
      </div>
      {!asking && <ErrorMessage error={mark.error} />}
      {asking && (
        <>
          <p className="text-neutral-600">{t('hr.hours.deduceHelp')}</p>
          <Form submit={action} pending={mark.isPending} error={mark.error} onSubmit={(v) => mark.mutate({ value: next, note: v.note })}>
            <Field name="note" label={t('hr.time.reasonRead')} maxLength={300} required />
          </Form>
        </>
      )}
    </li>
  )
}

function DayLine({ day }: { day: Day }) {
  const { t } = useTranslation()
  const parts = KINDS.filter((kind) => day.minutes[kind] > 0).map((kind) => `${t(`hr.hours.kinds.${kind}`)} ${duration(day.minutes[kind])}`)
  return (
    <div className="space-y-1">
      <p className="flex flex-wrap items-center gap-2"><strong>{showDates(`${dayName(day.day)} ${day.day}`)}</strong>
        {day.rest_day && <Badge tone="info">{t('hr.hours.restDay')}</Badge>}
        {day.holiday && <Badge tone="info">{t('hr.hours.holiday', { name: day.holiday })}</Badge>}
      </p>
      <p>{parts.join(' · ') || duration(0)}</p>
      {day.rest_note && <p>{t('hr.hours.restNote', { note: day.rest_note })}</p>}
      {day.refused > 0 && <p>{t('hr.hours.refused', { time: duration(day.refused) })}{day.note && ` · ${t('hr.time.noted', { note: day.note })}`}</p>}
    </div>
  )
}

/** Les mêmes chiffres pour la personne concernée. */
export function OwnHours({ person, rates }: { person: PersonHours; rates: HourRates }) {
  const { t } = useTranslation()
  const rate = useRate(rates)
  if (person.days.length === 0) return null
  const apart = person.days.filter((d) => d.rest_day || d.holiday || d.refused > 0)
  return (
    <div className="space-y-2 border-t pt-3">
      <h3 className="font-medium">{t('hr.hours.mine')}</h3>
      <dl className="max-w-md text-sm">
        {kindsOf([person.totals]).map((kind) => (
          <div key={kind} className="flex justify-between gap-4 py-0.5"><dt>{t(`hr.hours.kinds.${kind}`)}{rate(kind) && ` (${rate(kind)})`}</dt><dd className="tabular-nums">{duration(person.totals[kind])}</dd></div>
        ))}
      </dl>
      {apart.length > 0 && <ul className="space-y-2 text-sm">{apart.map((day) => <li key={day.day + day.department_id}><DayLine day={day} /></li>)}</ul>}
      <p className="text-sm text-neutral-600">{t('hr.hours.help')}</p>
    </div>
  )
}

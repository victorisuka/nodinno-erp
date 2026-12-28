import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useOrgQuery, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { addDays, duration, monday } from '@/features/maintenance/model'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { dayName, hours, type OwnFile, type OwnSpace, type OwnWeek, type PrivateData, type Salary, type Terms } from './model'
import { OwnLeaveSection } from './OwnLeave'
import { OwnTimeSection } from './OwnTime'
import { PrivateDetails } from './PrivateSection'
import { ContractBadge } from './shared'
import { OwnSwaps, SwapForm } from './Swaps'

const dayText = (day: string) => showDates(`${dayName(day)} ${day}`)

/** E213 : pensé pour le téléphone ; il ne dépend d'aucun établissement choisi. */
export function OwnPage() {
  const { t } = useTranslation()
  const found = useOrgQuery<OwnSpace>('hr/me')
  const me = found.data?.employee
  return (
    <AdminPage title={t('menu.hr.own')} subtitle={me && `${me.name} · ${t('hr.numberOf', { number: me.number })}${me.place ? ` · ${me.place.position}, ${me.place.department}` : ''}`} loading={found.isPending} error={found.error}>
      {me ? <Space me={me} /> : <p>{t('hr.own.unlinked')}</p>}
    </AdminPage>
  )
}

function Space({ me }: { me: OwnFile }) {
  const { t } = useTranslation()
  const [swapping, setSwapping] = useState('')
  const seen = useOrgMutation<void, string>((id) => ({ path: `hr/me/notices/${id}/seen` }))
  return (
    <>
      {me.to_confirm.length > 0 && (
        <section className="space-y-3 border-amber-400 bg-amber-50">
          <CardTitle>{t('hr.own.late')}</CardTitle>
          <ErrorMessage error={seen.error} />
          {me.to_confirm.map((n) => (
            <div key={n.id} className="flex flex-wrap items-center justify-between gap-3">
              <p>{showDates(t('hr.own.lateWeek', { department: n.department, week: n.week }))}</p>
              <Button variant="primary" disabled={seen.isPending} onClick={() => seen.mutate(n.id)}>{t('hr.own.seen')}</Button>
            </div>
          ))}
        </section>
      )}
      <OwnTasks me={me} />
      <OwnSwaps />
      <section className="space-y-3">
        <CardTitle>{t('hr.own.coming')}</CardTitle>
        {me.coming.length === 0 && <p>{t('hr.own.noShift')}</p>}
        <ul className="divide-y">
          {me.coming.map((s) => (
            <li key={s.id} className="flex flex-wrap items-baseline justify-between gap-2 py-3">
              <p><strong>{dayText(s.day)}</strong><br />{s.letter && `${s.letter} · `}{hours(s)}{s.break_minutes > 0 && ` (${t('hr.patterns.pause', { count: s.break_minutes })})`}</p>
              <span className="flex flex-wrap items-center gap-3">
                <span className="text-sm text-neutral-600">{s.position} · {s.department}, {s.establishment}</span>
                <Button aria-label={`${t('hr.swaps.propose')} : ${dayText(s.day)}`} onClick={() => setSwapping(swapping === s.id ? '' : s.id)}>{t(swapping === s.id ? 'common.cancel' : 'hr.swaps.propose')}</Button>
              </span>
              {swapping === s.id && <div className="w-full"><SwapForm shift={s} onDone={() => setSwapping('')} /></div>}
            </li>
          ))}
        </ul>
      </section>
      <OwnTimeSection today={me.today} />
      <OwnLeaveSection />
      <Weekly today={me.today} />
      <Contracts me={me} />
      <section className="space-y-3">
        <CardTitle>{t('hr.papers.title')}</CardTitle>
        {me.documents.length === 0 && <p>{t('hr.papers.none')}</p>}
        <ul className="divide-y">
          {me.documents.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
              <p>{d.name}<br /><span className="text-sm text-neutral-600">{t(`hr.papers.categories.${d.category}`)}{d.expires_on && showDates(`, ${t('hr.papers.until', { date: d.expires_on })}`)}</span></p>
              <DownloadButton path={`hr/me/documents/${d.id}`} label={t('hr.papers.open')} />
            </li>
          ))}
        </ul>
      </section>
      <OwnRecords me={me} />
      <Identity me={me} />
    </>
  )
}

/** Ce qu'on lui confie pour l'arrivée ou le départ d'une autre personne. */
function OwnTasks({ me }: { me: OwnFile }) {
  const { t } = useTranslation()
  const send = useOrgMutation<void, OwnFile['tasks'][number]>((task) => ({ path: `hr/me/tasks/${task.id}`, body: { version: task.version } }))
  if (me.tasks.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.own.tasks')}</CardTitle>
      <ErrorMessage error={send.error} />
      <ul className="divide-y">
        {me.tasks.map((task) => (
          <li key={task.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <div>
              <p><strong>{task.label}</strong> {task.due_on < me.today && <Badge tone="critical">{t('hr.journeys.overdue')}</Badge>}</p>
              <p className="text-sm text-neutral-600">{t(`hr.journeys.of.${task.kind}`, { name: task.employee })} · {showDates(t('hr.journeys.due', { date: task.due_on }))}</p>
            </div>
            <Button variant="primary" aria-label={t('hr.journeys.doNamed', { name: task.label })} disabled={send.isPending} onClick={() => send.mutate(task)}>{t('hr.journeys.do')}</Button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Ses certificats et ce qu'il doit rendre. */
function OwnRecords({ me }: { me: OwnFile }) {
  const { t } = useTranslation()
  return (
    <>
      {me.certificates.length > 0 && (
        <section className="space-y-3">
          <CardTitle>{t('hr.certificates.title')}</CardTitle>
          <ul className="divide-y">
            {me.certificates.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                <p>{c.training} {c.expires_on && c.expires_on < me.today && <Badge tone="critical">{t('hr.papers.expired')}</Badge>}<br /><span className="text-sm text-neutral-600">{showDates(c.expires_on ? t('hr.fromTo', { start: c.issued_on, end: c.expires_on }) : t('hr.since', { start: c.issued_on }))}</span></p>
                {c.has_file && <DownloadButton path={`hr/me/certificates/${c.id}/file`} label={t('hr.papers.open')} />}
              </li>
            ))}
          </ul>
        </section>
      )}
      {me.tips.length > 0 && (
        <section className="space-y-3">
          <CardTitle>{t('hr.tips.own')}</CardTitle>
          <ul className="divide-y">
            {me.tips.map((p, i) => <li key={i} className="flex flex-wrap items-baseline justify-between gap-2 py-3"><p>{p.outlet}<br /><span className="text-sm text-neutral-600">{showDates(t('hr.fromTo', { start: p.starts_on, end: p.ends_on }))}{p.minutes > 0 && ` · ${duration(p.minutes)}`}</span></p><strong>{amount(p.amount, p.currency)}</strong></li>)}
          </ul>
        </section>
      )}
      {me.items.length > 0 && (
        <section className="space-y-3">
          <CardTitle>{t('hr.own.items')}</CardTitle>
          <ul className="divide-y">
            {me.items.map((i) => <li key={i.id} className="py-3">{i.label}{i.reference && ` · ${i.reference}`}<br /><span className="text-sm text-neutral-600">{showDates(t('hr.items.since', { date: i.issued_on }))}</span></li>)}
          </ul>
        </section>
      )}
    </>
  )
}

/** Sa semaine, puis celle de son service : la feuille affichée au mur, sans rien de plus. */
function Weekly({ today }: { today: string }) {
  const { t } = useTranslation()
  const [week, setWeek] = useState(monday(today))
  const found = useOrgQuery<OwnWeek>(`hr/me/week?week=${week}`)
  const total = found.data?.shifts.reduce((sum, s) => sum + s.minutes, 0) ?? 0
  return (
    <section className="space-y-3">
      <CardTitle action={(
        <span className="flex gap-2">
          <Button onClick={() => setWeek(addDays(week, -7))}>{t('common.previous')}</Button>
          <Button onClick={() => setWeek(addDays(week, 7))}>{t('common.next')}</Button>
        </span>
      )}>{showDates(t('hr.planning.weekOf', { week }))}</CardTitle>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {found.data && (found.data.shifts.length === 0
        ? <p>{t('hr.own.freeWeek')}</p>
        : <p>{t('hr.own.weekTotal', { count: found.data.shifts.length, time: duration(total) })}</p>)}
      {found.data?.teams.map((team) => (
        <div key={team.department + team.establishment} className="space-y-2">
          <h3 className="font-semibold">{t('hr.own.team', { department: team.department, establishment: team.establishment })}</h3>
          <ul className="space-y-3">
            {Array.from({ length: 7 }, (_, i) => addDays(week, i)).map((day) => {
              const there = team.people.flatMap((p) => p.shifts.filter((s) => s.day === day).map((s) => ({ name: p.name, ...s })))
              return there.length > 0 && (
                <li key={day}>
                  <p className="text-sm font-semibold">{dayText(day)}</p>
                  <ul>{there.map((s, i) => <li key={i} className="flex justify-between gap-3 text-sm"><span>{s.name}</span><span>{s.letter && `${s.letter} · `}{hours(s)}</span></li>)}</ul>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </section>
  )
}

function Contracts({ me }: { me: OwnFile }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.contract.list')}</CardTitle>
      {me.contracts.length === 0 && <p>{t('hr.own.noContract')}</p>}
      <ul className="divide-y">
        {me.contracts.map((c) => (
          <li key={c.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p><strong>{t(`hr.contract.kinds.${c.kind}`)}</strong> · {c.legal_entity}<br /><span className="text-sm text-neutral-600">{showDates(c.ended_on ?? c.ends_on ? t('hr.fromTo', { start: c.starts_on, end: c.ended_on ?? c.ends_on }) : t('hr.since', { start: c.starts_on }))}</span></p>
              <ContractBadge row={c} />
            </div>
            {c.versions.map((v) => <SignedTerms key={v.id} terms={v} />)}
          </li>
        ))}
      </ul>
    </section>
  )
}

function SignedTerms({ terms }: { terms: Terms }) {
  const { t } = useTranslation()
  const [shown, setShown] = useState<Salary | null>(null)
  const read = useOrgMutation<Salary>(() => ({ path: `hr/me/terms/${terms.id}/salary` }), setShown)
  return (
    <div className="space-y-2 text-sm">
      <p>{showDates(terms.number === 1 ? t('hr.contract.original') : t('hr.contract.amendmentOf', { number: (terms.number ?? 1) - 1, date: terms.effective_on }))} · {terms.position}</p>
      <div className="flex flex-wrap items-center gap-2">
        {terms.has_salary && (shown?.salary
          ? <strong>{t('hr.contract.per', { amount: amount(shown.salary.amount, shown.salary.currency), frequency: t(`hr.contract.frequencies.${shown.salary.frequency}`) })}</strong>
          : <Button disabled={read.isPending} onClick={() => read.mutate(undefined)}>{t('hr.own.showSalary')}</Button>)}
        {terms.has_file && <DownloadButton path={`hr/me/terms/${terms.id}/file`} label={t('hr.contract.signedCopy')} />}
      </div>
      <ErrorMessage error={read.error} />
    </div>
  )
}

/** Ses données et son compte de paiement ; une correction passe par le service RH. */
function Identity({ me }: { me: OwnFile }) {
  const { t } = useTranslation()
  const [data, setData] = useState<PrivateData | null>(null)
  const read = useOrgMutation<PrivateData>(() => ({ path: 'hr/me/private', method: 'GET' }), setData)
  return (
    <section className="space-y-3">
      <CardTitle action={data && <Button onClick={() => setData(null)}>{t('hr.private.hide')}</Button>}>{t('hr.own.identity')}</CardTitle>
      <dl className="grid gap-3 sm:grid-cols-2">
        <div><dt className="text-sm text-neutral-600">{t('hr.phone')}</dt><dd>{me.phone || t('hr.none')}</dd></div>
        <div>
          <dt className="text-sm text-neutral-600">{t('hr.bank.title')}</dt>
          {me.bank.length === 0 && <dd>{t('hr.none')}</dd>}
          {me.bank.map((b) => <dd key={b.status + b.hint}>{t(`hr.bank.kinds.${b.kind}`)} …{b.hint} <Badge tone={b.status === 'en_vigueur' ? 'good' : 'warning'}>{t(`hr.bank.statuses.${b.status}`)}</Badge></dd>)}
        </div>
      </dl>
      {data ? <PrivateDetails data={data} /> : <Button disabled={read.isPending} onClick={() => read.mutate(undefined)}>{t('hr.own.showPrivate')}</Button>}
      <ErrorMessage error={read.error} />
      <p className="text-sm text-neutral-600">{t('hr.own.correct')}</p>
    </section>
  )
}

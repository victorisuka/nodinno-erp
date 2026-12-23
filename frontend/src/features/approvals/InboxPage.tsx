import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'

type Item = components['schemas']['ApprovalItem']
type Delegations = components['schemas']['Delegations']
type Outcome = 'approuve' | 'refuse' | 'renvoye'

const VIEWS = ['todo', 'pending', 'closed'] as const
const TONES: Record<string, Tone> = { en_attente: 'warning', approuvee: 'good', refusee: 'critical', renvoyee: 'info' }
const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** E139 : boîte des demandes d'accord de tous les établissements, et délégations (Achats, 6.3 et 6.4). */
export function InboxPage() {
  const { t } = useTranslation()
  const [view, setView] = useState<(typeof VIEWS)[number]>('todo')
  const list = useOrgQuery<Item[]>(`approvals?view=${view}`)
  return (
    <AdminPage title={t('menu.approvals.inbox')} subtitle={t('circuits.inboxHelp')}>
      <section className="space-y-4">
        <div className="flex flex-wrap gap-2">
          {VIEWS.map((v) => (
            <Button key={v} aria-pressed={view === v} variant={view === v ? 'primary' : 'secondary'} onClick={() => setView(v)}>
              {t(`circuits.views.${v}`)}
            </Button>
          ))}
        </div>
        <ErrorMessage error={list.error} />
        {list.data?.length === 0 && <p>{t(`circuits.empty.${view}`)}</p>}
        <ul className="divide-y">{list.data?.map((item) => <Request key={item.id} item={item} />)}</ul>
      </section>
      <DelegationSection />
    </AdminPage>
  )
}

function Request({ item }: { item: Item }) {
  const { t } = useTranslation()
  const [answer, setAnswer] = useState<Outcome | null>(null)
  const decide = useOrgMutation<Item, { outcome: Outcome; comment: string }>(
    (body) => ({ path: `approvals/${item.id}/decide`, body }), () => setAnswer(null),
  )
  const name = `${t(item.label)} ${item.reference}`
  return (
    <li className="space-y-2 py-4 first:pt-0 last:pb-0">
      <p className="flex flex-wrap items-center gap-2">
        {item.route ? <Link className="font-semibold underline" to={`${item.route}/${item.object_id}`}>{name}</Link> : <strong>{name}</strong>}
        {item.object_version > 1 && <span className="text-sm text-neutral-600">{t('circuits.version', { version: item.object_version })}</span>}
        <Badge tone={TONES[item.status]}>{t(`circuits.statuses.${item.status}`)}</Badge>
        {item.late && <Badge tone="critical">{t('circuits.late')}</Badge>}
      </p>
      <p className="text-lg font-semibold">{amount(item.amount, item.currency)}</p>
      <p className="text-sm text-neutral-600">
        {[item.title, item.establishment_name, t('circuits.askedBy', { name: item.requested_by_name, date: moment(item.created_at) })].filter(Boolean).join(' · ')}
      </p>
      <ol className="space-y-1 text-sm">
        {item.steps.map((step) => {
          const done = item.decisions.find((d) => d.position === step.position)
          return (
            <li key={step.position}>
              {t('circuits.step', { position: step.position, role: step.role_name })}{' : '}
              {done
                ? <>{t(`circuits.outcomes.${done.outcome}`, { name: done.user_name, date: moment(done.decided_at) })}
                  {done.behalf_name && ` ${t('circuits.onBehalf', { name: done.behalf_name })}`}
                  {done.comment && ` — ${done.comment}`}</>
                : t(item.status !== 'en_attente' ? 'circuits.notAsked' : step.asked_at ? 'circuits.waiting' : 'circuits.next')}
            </li>
          )
        })}
      </ol>
      {item.can_decide && !answer && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" aria-label={t('circuits.approveNamed', { name })} onClick={() => setAnswer('approuve')}>{t('circuits.approve')}</Button>
          <Button aria-label={t('circuits.returnNamed', { name })} onClick={() => setAnswer('renvoye')}>{t('circuits.return')}</Button>
          <Button variant="danger" aria-label={t('circuits.refuseNamed', { name })} onClick={() => setAnswer('refuse')}>{t('circuits.refuse')}</Button>
        </div>
      )}
      {item.can_decide && item.behalf_name && <p className="text-sm">{t('circuits.willActFor', { name: item.behalf_name })}</p>}
      {answer && (
        <Form key={answer} pending={decide.isPending} error={decide.error} submit={t(`circuits.confirm.${answer}`)}
          onSubmit={(v) => decide.mutate({ outcome: answer, comment: v.comment })}>
          <Field name="comment" label={t(answer === 'approuve' ? 'circuits.comment' : 'circuits.reason')} maxLength={500} required={answer !== 'approuve'} autoFocus />
          <Button onClick={() => { setAnswer(null); decide.reset() }}>{t('common.cancel')}</Button>
        </Form>
      )}
    </li>
  )
}

/** Prêter son pouvoir pendant une absence ; seules les personnes qui approuvent déjà sont proposées. */
function DelegationSection() {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const data = useOrgQuery<Delegations>('approval-delegations')
  const create = useOrgMutation<Delegations, Record<string, string>>((body) => ({ path: 'approval-delegations', body }), () => setAdding(false))
  const revoke = useOrgMutation((id: string) => ({ path: `approval-delegations/${id}/revoke` }))
  if (!data.data) return <ErrorMessage error={data.error} />
  const { delegations, candidates, today } = data.data
  return (
    <section className="space-y-4">
      <CardTitle action={!adding && candidates.length > 0 && <Button onClick={() => setAdding(true)}>{t('circuits.delegation.add')}</Button>}>
        {t('circuits.delegation.title')}
      </CardTitle>
      <p className="text-sm text-neutral-600">{t(candidates.length ? 'circuits.delegation.help' : 'circuits.delegation.nobody')}</p>
      {adding && (
        <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('circuits.delegation.submit')}>
          <Select name="delegate_id" label={t('circuits.delegation.to')} required defaultValue="">
            <option value="" disabled>{t('circuits.choose')}</option>
            {candidates.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
          <Field name="starts_on" type="date" label={t('circuits.delegation.from')} defaultValue={today} required />
          <Field name="ends_on" type="date" label={t('circuits.delegation.until')} min={today} required />
          <Field name="reason" label={t('circuits.delegation.reason')} maxLength={200} />
          <Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>
        </Form>
      )}
      <ul className="divide-y">
        {delegations.map((d) => (
          <li key={d.id} className="py-3 flex flex-wrap items-center justify-between gap-3">
            <p>
              {t('circuits.delegation.row', { from: d.delegator_name, to: d.delegate_name })}
              <span className="block text-sm text-neutral-600">
                {[t('circuits.delegation.period', { start: showDates(d.starts_on), end: showDates(d.ends_on) }), d.reason].filter(Boolean).join(' · ')}
              </span>
            </p>
            {d.mine && <Button disabled={revoke.isPending} aria-label={t('circuits.delegation.stopNamed', { name: d.delegate_name })} onClick={() => revoke.mutate(d.id)}>{t('circuits.delegation.stop')}</Button>}
          </li>
        ))}
      </ul>
      <ErrorMessage error={revoke.error} />
    </section>
  )
}

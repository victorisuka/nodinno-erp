import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { LEVEL_TONES, SWAP_TONES, dayName, hours, type OwnShift, type OwnSwap, type ShiftSwap, type SwapCheck, type SwapColleague, type SwapList } from './model'

const when = (shift: OwnShift) => `${dayName(shift.day)} ${showDates(shift.day)}, ${hours(shift)}`

/** Qui donne quoi à qui, et ce qui est demandé en retour. */
function SwapText({ row }: { row: ShiftSwap }) {
  const { t } = useTranslation()
  return (
    <div>
      <p><strong>{row.giver}</strong> → <strong>{row.taker || t('hr.swaps.everyone')}</strong> <Badge tone={SWAP_TONES[row.status]}>{t(`hr.swaps.statuses.${row.status}`)}</Badge></p>
      <p>{when(row.shift)} · {row.shift.position}, {row.shift.department}</p>
      {row.return_shift && <p>{t('hr.swaps.against', { shift: when(row.return_shift) })}</p>}
      {row.note && <p className="text-sm text-neutral-600">« {row.note} »</p>}
      {row.reason && <p className="text-sm">{t('hr.swaps.reason', { reason: row.reason })}</p>}
    </div>
  )
}

/** Proposer un de ses créneaux, depuis le téléphone (4.5). */
export function SwapForm({ shift, onDone }: { shift: OwnShift; onDone: () => void }) {
  const { t } = useTranslation()
  const [who, setWho] = useState('')
  const people = useOrgQuery<SwapColleague[]>(`hr/me/swaps/options?shift=${shift.id}`)
  const send = useOrgMutation<void, Record<string, string>>((v) => ({
    path: 'hr/me/swaps', body: { shift_id: shift.id, colleague_id: who || null, return_shift_id: v.return_shift_id || null, note: v.note },
  }), onDone)
  if (!people.data) return people.isPending ? <Loading /> : <ErrorMessage error={people.error} />
  if (people.data.length === 0) return <p>{t('hr.swaps.nobody')}</p>
  const theirs = people.data.find((p) => p.id === who)?.shifts ?? []
  return (
    <div className="card">
      <Form onSubmit={(v) => send.mutate(v)} pending={send.isPending} error={send.error} submit={t('hr.swaps.send')}>
        <Select label={t('hr.swaps.colleague')} value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">{t('hr.swaps.wholeTeam')}</option>
          {people.data.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        {theirs.length > 0 && (
          <Select key={who} name="return_shift_id" label={t('hr.swaps.inReturn')} defaultValue="">
            <option value="">{t('hr.swaps.nothing')}</option>
            {theirs.map((s) => <option key={s.id} value={s.id}>{when(s)}</option>)}
          </Select>
        )}
        <Field name="note" label={t('hr.swaps.note')} maxLength={300} />
        <p className="text-sm text-neutral-600">{t('hr.swaps.help')}</p>
      </Form>
    </div>
  )
}

type Answer = { row: OwnSwap; action: 'accepter' | 'refuser' | 'retirer' }

/** Ses échanges, et ceux proposés à tout son service. */
export function OwnSwaps() {
  const { t } = useTranslation()
  const list = useOrgQuery<OwnSwap[]>('hr/me/swaps')
  const answer = useOrgMutation<void, Answer>(({ row, action }) => ({ path: `hr/me/swaps/${row.id}/answer`, body: { action, version: row.version } }))
  if (!list.data?.length) return <ErrorMessage error={list.error} />
  const button = (row: OwnSwap, action: Answer['action'], label: string) => (
    <Button variant={action === 'accepter' ? 'primary' : 'secondary'} aria-label={`${t(label)} : ${when(row.shift)}`} disabled={answer.isPending} onClick={() => answer.mutate({ row, action })}>{t(label)}</Button>
  )
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.swaps.title')}</CardTitle>
      <ErrorMessage error={answer.error} />
      <ul className="divide-y">
        {list.data.map((row) => {
          const live = row.status === 'proposee' || row.status === 'acceptee'
          return (
            <li key={row.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
              <SwapText row={row} />
              {live && (
                <span className="flex flex-wrap gap-2">
                  {row.side !== 'donne' && row.status === 'proposee' && button(row, 'accepter', row.side === 'libre' ? 'hr.swaps.take' : 'hr.swaps.accept')}
                  {row.side === 'recoit' && button(row, 'refuser', row.status === 'proposee' ? 'hr.swaps.decline' : 'hr.swaps.giveUp')}
                  {row.side === 'donne' && button(row, 'retirer', 'hr.swaps.withdraw')}
                </span>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** Côté chef : l'échange ne vaut qu'une fois validé (RG-PLN-04). */
export function SwapsToApprove() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const list = useHereQuery<SwapList>('hr/shift-swaps')
  const { waiting = [], recent = [] } = list.data ?? {}
  if (waiting.length + recent.length === 0) return <ErrorMessage error={list.error} />
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.swaps.title')}</CardTitle>
      {waiting.length === 0 && <p>{t('hr.swaps.noneWaiting')}</p>}
      <ul className="divide-y">
        {waiting.map((row) => {
          const name = `${row.giver} → ${row.taker}, ${showDates(row.shift.day)}`
          return (
            <li key={row.id} className="space-y-3 py-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <SwapText row={row} />
                {row.mine
                  ? <p className="text-sm text-neutral-600">{t('hr.swaps.ownOne')}</p>
                  : <Button aria-label={t('hr.swaps.reviewNamed', { name })} onClick={() => setOpen(open === row.id ? '' : row.id)}>{t(open === row.id ? 'common.close' : 'hr.swaps.review')}</Button>}
              </div>
              {open === row.id && <Decision row={row} onDone={() => setOpen('')} />}
            </li>
          )
        })}
      </ul>
      {recent.length > 0 && (
        <details>
          <summary className="min-h-11 cursor-pointer font-semibold">{t('hr.swaps.recent')}</summary>
          <ul className="divide-y">{recent.map((row) => <li key={row.id} className="py-3"><SwapText row={row} />{row.decided_by && <p className="text-sm text-neutral-600">{t('hr.swaps.by', { name: row.decided_by })}</p>}</li>)}</ul>
        </details>
      )}
    </section>
  )
}

function Decision({ row, onDone }: { row: ShiftSwap; onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [refusing, setRefusing] = useState(false)
  const check = useHereQuery<SwapCheck>(`hr/shift-swaps/${row.id}/check`)
  const approve = useOrgMutation<void, Record<string, string>>((v) => ({ path: `hr/shift-swaps/${row.id}/approve`, here: true, body: { version: row.version, override_reason: v.override_reason ?? '' } }), onDone)
  const refuse = useOrgMutation<void, Record<string, string>>((v) => ({ path: `hr/shift-swaps/${row.id}/refuse`, here: true, body: { version: row.version, reason: v.reason } }), onDone)
  if (check.isPending) return <Loading />
  const issues = check.data?.issues ?? []
  const alerts = issues.some((i) => i.level === 'alerte')
  const blocked = !check.data || issues.some((i) => i.level === 'blocage') ? 'hr.swaps.blocked' : alerts && !canHere('shift.override') ? 'hr.planning.noOverride' : null
  return (
    <div className="card space-y-3">
      <ErrorMessage error={check.error} />
      {check.data && issues.length === 0 && <p>{t('hr.swaps.noIssue')}</p>}
      <ul className="space-y-2">
        {issues.map((i, n) => <li key={n} className="flex flex-wrap items-baseline gap-2"><Badge tone={LEVEL_TONES[i.level]}>{t(`hr.planning.levels.${i.level}`)}</Badge><span className="min-w-0 flex-1">{showDates(i.message)}</span></li>)}
      </ul>
      {check.data && blocked && <p className="font-semibold">{t(blocked)}</p>}
      {!blocked && !refusing && (
        <Form onSubmit={(v) => approve.mutate(v)} pending={approve.isPending} error={approve.error} submit={t('hr.swaps.approve')}>
          {alerts && <Field name="override_reason" label={t('hr.planning.overrideReason')} required maxLength={300} />}
          <p className="text-sm text-neutral-600">{t('hr.swaps.approveHelp')}</p>
        </Form>
      )}
      {refusing
        ? <Form onSubmit={(v) => refuse.mutate(v)} pending={refuse.isPending} error={refuse.error} submit={t('hr.swaps.refuse')}><Field name="reason" label={t('hr.swaps.refuseReason')} required maxLength={300} /></Form>
        : <Button onClick={() => setRefusing(true)}>{t('hr.swaps.refuse')}</Button>}
    </div>
  )
}

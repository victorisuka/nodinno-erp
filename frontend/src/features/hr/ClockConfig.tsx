import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import type { ClockTerminal, PairingCode } from './model'

const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
type Shown = PairingCode & { name: string }

/** Tablettes de pointage de l'établissement : déclarer, redonner un code, révoquer. */
export function ClockTerminals() {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const [code, setCode] = useState<Shown | null>(null)
  const [leaving, setLeaving] = useState<ClockTerminal | null>(null)
  const list = useHereQuery<ClockTerminal[]>('hr/clock-terminals')
  const ask = useOrgMutation<PairingCode, { name: string; row?: ClockTerminal }>(({ name, row }) => ({ path: row ? `hr/clock-terminals/${row.id}/code` : 'hr/clock-terminals', here: true, body: row ? {} : { name } }), () => setAdding(false))
  const show = (name: string, row?: ClockTerminal) => ask.mutate({ name, row }, { onSuccess: (made) => setCode({ ...made, name }) })
  const revoke = useOrgMutation<void, { row: ClockTerminal; reason?: string }>(({ row, reason }) => ({ path: `hr/clock-terminals/${row.id}/revoke`, here: true, body: { reason } }), () => { setLeaving(null); setCode(null) })
  const queued = revoke.error instanceof ApiError && revoke.error.code === 'FILE_NON_VIDE'
  const toggle = (row: ClockTerminal | null) => { revoke.reset(); setLeaving(row) }
  return (
    <section className="space-y-4">
      <CardTitle action={list.data && <Button variant="primary" onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'hr.terminals.add')}</Button>}>{t('hr.terminals.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.terminals.help')}</p>
      {code && (
        <div role="status" className="card space-y-2">
          <p>{t('hr.terminals.codeFor', { name: code.name })}</p>
          <p className="font-display text-4xl font-semibold tracking-widest">{code.code}</p>
          <p className="text-neutral-600">{t('hr.terminals.codeHelp', { address: `${window.location.origin}/pointage`, time: new Date(code.expires_at).toLocaleTimeString('fr-FR', { timeStyle: 'short' }) })}</p>
          <Button onClick={() => setCode(null)}>{t('common.close')}</Button>
        </div>
      )}
      {adding && <div className="card"><Form submit={t('hr.terminals.create')} pending={ask.isPending} error={null} onSubmit={(v) => show(v.name)}><Field name="name" label={t('hr.terminals.name')} placeholder={t('hr.terminals.example')} maxLength={60} required /></Form></div>}
      <ErrorMessage error={list.error ?? ask.error} />
      {list.isPending && <Loading />}
      {list.data?.length === 0 && !adding && <p>{t('hr.terminals.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p><strong>{row.name}</strong> <Badge tone={row.status === 'actif' ? 'good' : 'warning'}>{t(`hr.terminals.statuses.${row.status}`)}</Badge><br />
                <span className="text-sm text-neutral-600">{row.last_seen_at ? t('hr.terminals.seen', { when: moment(row.last_seen_at) }) : t('hr.terminals.neverSeen')}</span>
                {(row.pending_entries ?? 0) > 0 && <strong className="block text-sm text-amber-900">{t('hr.terminals.pending', { count: row.pending_entries })}</strong>}</p>
              <span className="flex flex-wrap gap-2">
                <Button aria-label={t('hr.terminals.newCodeNamed', { name: row.name })} disabled={ask.isPending} onClick={() => show(row.name, row)}>{t('hr.terminals.newCode')}</Button>
                <Button aria-label={t('hr.terminals.revokeNamed', { name: row.name })} onClick={() => toggle(leaving?.id === row.id ? null : row)}>{t('hr.terminals.revoke')}</Button>
              </span>
            </div>
            {leaving?.id === row.id && (
              <form className="card space-y-3" onSubmit={(e) => { e.preventDefault(); revoke.mutate({ row, reason: queued ? String(new FormData(e.currentTarget).get('reason')) : undefined }) }}>
                <p>{t('hr.terminals.revokeConfirm', { name: row.name })}</p>
                <ErrorMessage error={revoke.error} />
                {queued && <Field name="reason" label={t('hr.time.reason')} maxLength={300} required />}
                <span className="flex gap-2">
                  <Button type="submit" variant="danger" disabled={revoke.isPending}>{t('hr.terminals.revoke')}</Button>
                  <Button onClick={() => toggle(null)}>{t('common.cancel')}</Button>
                </span>
              </form>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Code de pointage d'un salarié : provisoire, montré une fois ; le sien reste secret. */
export function ClockCodeSection({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const { t } = useTranslation()
  const [code, setCode] = useState<PairingCode | null>(null)
  const path = `hr/employees/${employeeId}/clock-code`
  const found = useHereQuery<{ state: 'aucun' | 'provisoire' | 'expire' | 'choisi' }>(path)
  const give = useOrgMutation<PairingCode>(() => ({ path, here: true }), setCode)
  const drop = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => setCode(null))
  const state = found.data?.state
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.code.title')}</CardTitle>
      {found.isPending && <Loading />}
      {state && <p>{t(`hr.code.states.${state}`)}</p>}
      {code && (
        <div role="status" className="card space-y-2">
          <p className="font-display text-4xl font-semibold tracking-widest">{code.code}</p>
          <p className="text-neutral-600">{t('hr.code.once', { date: new Date(code.expires_at).toLocaleDateString('fr-FR') })}</p>
        </div>
      )}
      <ErrorMessage error={found.error ?? give.error ?? drop.error} />
      {editable && state && (
        <span className="flex flex-wrap gap-2">
          <Button disabled={give.isPending} onClick={() => give.mutate(undefined)}>{t(state === 'aucun' ? 'hr.code.give' : 'hr.code.replace')}</Button>
          {state !== 'aucun' && <Button disabled={drop.isPending} onClick={() => drop.mutate(undefined)}>{t('hr.code.remove')}</Button>}
        </span>
      )}
      <p className="text-sm text-neutral-600">{t('hr.code.help')}</p>
    </section>
  )
}

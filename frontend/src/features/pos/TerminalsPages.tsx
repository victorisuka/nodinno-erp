import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { ApiError } from '@/api/client'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { useSetup, type Outlet, type Terminal } from './model'
import { useCurrentTerminal, useDevice } from './terminal'

type Code = components['schemas']['TerminalCode']
type Key = components['schemas']['TerminalKey']
const TONES: Record<Terminal['status'], Tone> = { a_associer: 'warning', actif: 'good', revoque: 'neutral' }
const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** E105 Terminaux : déclarer un appareil, le déplacer, le révoquer (3.1 et 14.5). */
export function TerminalsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<Terminal[]>('pos/terminals')
  const outlets = useHereQuery<Outlet[]>('pos/outlets')
  const [editing, setEditing] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [code, setCode] = useState<Code | null>(null)
  const renew = useOrgMutation<Code, Terminal>((row) => ({ path: `pos/terminals/${row.id}/code`, here: true }), setCode)
  // Révoquer un appareil qui n'a pas tout envoyé perd ces ventes : il faut le dire et l'écrire.
  const [abandoning, setAbandoning] = useState<Terminal | null>(null)
  const revoke = useOrgMutation<Terminal, { row: Terminal; reason?: string }>(({ row, reason }) => ({ path: `pos/terminals/${row.id}/revoke`, here: true, body: reason ? { reason } : {} }), () => { setCode(null); setAbandoning(null) })
  const queued = revoke.error instanceof ApiError && revoke.error.code === 'FILE_NON_VIDE'
  if (!establishmentId) return <AdminPage title={t('menu.pos.terminals')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const ready = (outlets.data?.length ?? 0) > 0
  return (
    <AdminPage title={t('menu.pos.terminals')} subtitle={t('pos.terminalsHelp')} loading={list.isPending || outlets.isPending}
      error={list.error ?? outlets.error}
      actions={ready && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('pos.newTerminal')}</Button>}>
      {!ready && <p>{t('pos.outletFirst')}</p>}
      {code && (
        <section className="space-y-2" role="status">
          <CardTitle action={<Button onClick={() => setCode(null)}>{t('pos.close')}</Button>}>{t('pos.codeFor', { name: code.terminal.name })}</CardTitle>
          <p className="font-display text-4xl font-semibold tracking-widest">{code.code}</p>
          <p className="text-neutral-600">{t('pos.codeHelp', { time: new Date(code.expires_at).toLocaleTimeString('fr-FR', { timeStyle: 'short' }) })}</p>
        </section>
      )}
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('pos.cancel')}</Button>}>{t('pos.newTerminal')}</CardTitle>
          <TerminalForm outlets={outlets.data ?? []} onCreated={(created) => { setAdding(false); setCode(created) }} />
        </section>
      )}
      {list.data?.length === 0 && <p>{t('pos.noTerminal')}</p>}
      <ErrorMessage error={renew.error ?? revoke.error} />
      {queued && abandoning && (
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); revoke.mutate({ row: abandoning, reason: String(new FormData(e.currentTarget).get('reason')) }) }}>
          <p className="basis-full">{t('pos.offline.abandonHelp', { name: abandoning.name })}</p>
          <Field name="reason" label={t('pos.offline.reason')} required maxLength={300} />
          <Button type="submit" disabled={revoke.isPending}>{t('pos.offline.abandon')}</Button>
        </form>
      )}
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{row.name}</strong> <Badge tone={TONES[row.status]}>{t(`pos.terminalStatus.${row.status}`)}</Badge>
                </p>
                <p className="text-sm text-neutral-600">
                  {row.outlet_name} · {row.register_name ?? t('pos.noOwnRegister')}
                  {' '}· {row.last_seen_at ? t('pos.seen', { when: moment(row.last_seen_at) }) : t('pos.neverSeen')}
                  {row.pending_operations > 0 && <strong className="block text-amber-900">{t('pos.offline.waiting', { count: row.pending_operations })}</strong>}
                </p>
              </div>
              {row.status !== 'revoque' && (
                <div className="flex flex-wrap gap-2">
                  <Button aria-label={t('pos.editNamed', { name: row.name })} onClick={() => setEditing(editing === row.id ? null : row.id)}>{t('pos.edit')}</Button>
                  <Button disabled={renew.isPending} onClick={() => renew.mutate(row)}>{t('pos.newCode')}</Button>
                  <Button disabled={revoke.isPending} onClick={() => {
                    if (window.confirm(t('pos.confirmRevoke', { name: row.name }))) {
                      setAbandoning(row)
                      revoke.mutate({ row })
                    }
                  }}>{t('pos.revoke')}</Button>
                </div>
              )}
            </div>
            {editing === row.id && <TerminalForm key={row.version} terminal={row} outlets={outlets.data ?? []} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

function TerminalForm({ terminal, outlets, onCreated, onDone }: {
  terminal?: Terminal
  outlets: Outlet[]
  onCreated?: (code: Code) => void
  onDone?: () => void
}) {
  const { t } = useTranslation()
  const setup = useSetup()
  const [outletId, setOutletId] = useState(terminal?.outlet_id ?? outlets[0]?.id ?? '')
  const allowed = outlets.find((o) => o.id === outletId)?.register_ids ?? []
  const registers = setup.data?.registers.filter((r) => allowed.includes(r.id)) ?? []
  const save = useOrgMutation<Code & Terminal, Record<string, string>>((v) => ({
    path: terminal ? `pos/terminals/${terminal.id}` : 'pos/terminals',
    method: terminal ? 'PATCH' : 'POST',
    here: true,
    body: {
      name: v.name, outlet_id: outletId, register_id: v.register_id || null,
      ...(terminal ? { version: terminal.version } : {}),
    },
  }), (saved) => (terminal ? onDone?.() : onCreated?.(saved)))
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(terminal ? 'profile.save' : 'pos.getCode')}>
      <Field name="name" label={t('pos.terminalName')} placeholder={t('pos.terminalExample')} defaultValue={terminal?.name} maxLength={60} required />
      <Select label={t('pos.outlet')} value={outletId} onChange={(e) => setOutletId(e.target.value)}>
        {outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </Select>
      <Select key={`${outletId}-${registers.length}`} name="register_id" label={t('pos.register')} defaultValue={terminal?.register_id ?? ''}>
        <option value="">{t('pos.noOwnRegister')}</option>
        {registers.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </Select>
    </Form>
  )
}

/** Sur l'appareil lui-même : dire quel terminal il est, ou saisir le code du responsable. */
export function DevicePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const device = useDevice()
  const current = useCurrentTerminal()
  const pair = useOrgMutation<Key, Record<string, string>>(
    (v) => ({ path: 'pos/terminals/pair', here: true, body: { code: v.code } }),
    // La clé est gardée avant que l'écran ne redemande quel terminal est cet appareil.
    (paired) => { device.keep(paired.key); void current.refetch() },
  )
  if (!establishmentId) return <AdminPage title={t('menu.pos.device')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  // Révoqué ou inconnu : la clé ne vaut plus rien, l'appareil peut être déclaré de nouveau.
  const refused = current.error instanceof ApiError && ['TERMINAL_REVOQUE', 'TERMINAL_INCONNU'].includes(current.error.code)
  return (
    <AdminPage title={t('menu.pos.device')} loading={current.isPending} error={refused ? null : current.error}>
      {refused && <ErrorMessage error={current.error} />}
      {current.data && !refused ? (
        <section className="space-y-3">
          <p>{t('pos.thisDevice')} <strong>{current.data.name}</strong></p>
          <p className="text-neutral-600">{current.data.outlet_name} · {current.data.register_name ?? t('pos.noOwnRegister')}</p>
          <Button onClick={() => {
            if (window.confirm(t('pos.confirmForget'))) { device.forget(); void current.refetch() }
          }}>{t('pos.forget')}</Button>
        </section>
      ) : (
        <section className="space-y-4">
          <p>{t('pos.deviceHelp')}</p>
          <Form onSubmit={pair.mutate} pending={pair.isPending} error={pair.error} submit={t('pos.pair')}>
            <Field name="code" label={t('pos.pairingCode')} placeholder="ABCD-2345" autoComplete="off" autoCapitalize="characters" maxLength={20}
              className="uppercase tracking-widest" required />
          </Form>
        </section>
      )}
    </AdminPage>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Button, ErrorMessage } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { useOfflineReady } from './offline/hooks'
import { PinPad } from './PinPad'
import { closeFloorScreen, GONE, lockTerminal, openFloorScreen, useServer, useServers, type Servers, type ServerSession } from './server'

/**
 * E90 : sur un terminal déclaré où des codes PIN existent, la salle demande qui sert. Ailleurs,
 * elle reste ouverte au compte connecté.
 */
export function ServerGate({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const server = useServer((state) => state.server)
  const servers = useServers()
  const seconds = servers.data?.lock_seconds ?? 60

  useOfflineReady(!!servers.data && (!servers.data.servers.length || !!server))

  const lock = useCallback(() => lockTerminal(organisationId, establishmentId), [organisationId, establishmentId])

  // Ce qu'un serveur a chargé ne se montre pas au suivant.
  useEffect(() => useServer.subscribe((now, before) => {
    if (now.server || !before.server) return
    queryClient.removeQueries({
      queryKey: ['org', organisationId, 'here', establishmentId],
      predicate: ({ queryKey }) => String(queryKey[queryKey.length - 1]).startsWith('pos/orders/'),
    })
  }), [queryClient, organisationId, establishmentId])

  useEffect(() => {
    if (!server) return
    let timer = setTimeout(lock, seconds * 1000)
    const again = () => { clearTimeout(timer); timer = setTimeout(lock, seconds * 1000) }
    const events = ['pointerdown', 'keydown'] as const
    events.forEach((name) => document.addEventListener(name, again))
    return () => { clearTimeout(timer); events.forEach((name) => document.removeEventListener(name, again)) }
  }, [server, seconds, lock])

  // useLayoutEffect : le compte est juste avant que l'écran suivant ne lance ses requêtes.
  useLayoutEffect(() => {
    openFloorScreen()
    return () => closeFloorScreen(lock)
  }, [lock])

  if (!establishmentId) return children
  if (!servers.data) return <AdminPage title={t('menu.pos.floor')} loading={servers.isPending} error={servers.error}>{null}</AdminPage>
  // Révoqué, le terminal ne montre plus rien (14.5) ; une simple coupure, elle, ne ferme pas l'écran.
  if (servers.error instanceof ApiError && GONE.includes(servers.error.code)) return <AdminPage title={t('menu.pos.floor')} error={servers.error}>{null}</AdminPage>
  if (!servers.data.servers.length) return children
  if (!server) return <LockScreen people={servers.data.servers} />
  return children
}

/** Qui sert, et de quoi passer la main ; vide sans code PIN. */
export function CurrentServer() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const server = useServer((state) => state.server)
  if (!server) return null
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span>{t('pos.pin.current')} <strong>{server.name}</strong></span>
      <Button className="min-h-11" onClick={() => lockTerminal(organisationId, establishmentId)}>{t('pos.pin.lock')}</Button>
    </div>
  )
}

function LockScreen({ people }: { people: Servers['servers'] }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const navigate = useNavigate()
  const [who, setWho] = useState<string | null>(null)
  const person = people.find((p) => p.id === who)
  const enter = useMutation({
    mutationFn: (pin: string) => request<ServerSession>('pos/terminals/current/pin-login', {
      method: 'POST', body: { pin_id: who, pin }, organisationId, establishmentId,
    }),
    onSuccess: (session) => {
      const { last, enter: open } = useServer.getState()
      if (last && last !== session.id) void navigate('/salle')
      open(session)
    },
  })
  return (
    <AdminPage title={t('pos.pin.locked')} subtitle={person ? undefined : t('pos.pin.who')}>
      {person ? (
        <section className="space-y-4">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-lg font-semibold">{person.name}</h2>
            <Button className="min-h-11" onClick={() => { enter.reset(); setWho(null) }}>{t('pos.pin.other')}</Button>
          </div>
          <ErrorMessage error={enter.error} />
          <PinPad label={t('pos.pin.codeOf', { name: person.name })} submit={t('pos.pin.enter')} pending={enter.isPending} onSubmit={enter.mutate} />
        </section>
      ) : (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {people.map((p) => (
            <li key={p.id}><Button className="min-h-16 w-full text-base" onClick={() => setWho(p.id)}>{p.name}</Button></li>
          ))}
        </ul>
      )}
    </AdminPage>
  )
}

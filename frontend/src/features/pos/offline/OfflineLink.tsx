import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { useMinute } from '../orders'
import { slot } from '../terminal'
import { goOffline, reconnect } from './link'
import { deadline, enterPlace, useOffline } from './store'

const PROBE = 10_000
const time = (value: number) => new Date(value).toLocaleTimeString('fr-FR', { timeStyle: 'short' })

/** Bandeau permanent (9.1) et retour du réseau, sur tous les écrans d'un terminal déclaré. */
export function OfflineLink() {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const queryClient = useQueryClient()
  const { mode, queue, problem, blocked } = useOffline()
  const now = useMinute()
  const until = deadline()
  const over = until !== null && until < now
  const isTerminal = !!establishmentId && !!localStorage.getItem(slot(organisationId, establishmentId))

  const attempt = useCallback(async () => {
    if (!establishmentId || !await reconnect(organisationId, establishmentId)) return
    const here = ['org', organisationId, 'here', establishmentId]
    // Les commandes ont pu changer de contenu, et une version locale ne vaut plus rien.
    queryClient.removeQueries({ queryKey: here, type: 'inactive' })
    await queryClient.resetQueries({ queryKey: here, predicate: ({ queryKey }) => String(queryKey[queryKey.length - 1]).startsWith('pos/orders/') })
    await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
  }, [organisationId, establishmentId, queryClient])

  useEffect(() => {
    if (!isTerminal || !establishmentId) return
    enterPlace(organisationId, establishmentId)
    // Le navigateur peut vider ce qu'il garde quand la place manque : on lui demande de n'en rien faire.
    void navigator.storage?.persist?.()
    const back = () => void attempt()
    window.addEventListener('offline', goOffline)
    window.addEventListener('online', back)
    return () => { window.removeEventListener('offline', goOffline); window.removeEventListener('online', back) }
  }, [isTerminal, organisationId, establishmentId, attempt])

  useEffect(() => {
    if (!isTerminal || mode !== 'offline') return
    const first = setTimeout(() => void attempt())
    const timer = setInterval(() => void attempt(), PROBE)
    return () => { clearTimeout(first); clearInterval(timer) }
  }, [isTerminal, mode, attempt])

  if (!isTerminal) return null
  const conflicts = blocked > 0 && mode === 'online' && (
    <Strip tone="border-red-300 bg-red-50 text-red-900">
      <span>{t('pos.offline.blocked', { count: blocked })}</span>
      {canHere('sync_conflict.resolve') && <Link to="/synchronisation" className="underline">{t('menu.pos.sync')}</Link>}
      <Button className="min-h-11" onClick={() => useOffline.setState({ blocked: 0 })}>{t('pos.board.seen')}</Button>
    </Strip>
  )
  if (mode === 'online') return conflicts || null
  const signedOut = problem instanceof ApiError && problem.status === 403
  return (
    <Strip tone={mode === 'syncing' ? 'border-sky-300 bg-sky-50 text-sky-900' : 'border-amber-400 bg-amber-100 text-amber-950'}>
      <strong>{t(mode === 'syncing' ? 'pos.offline.syncing' : 'pos.offline.offline')}</strong>
      <span>{t('pos.offline.waiting', { count: queue.length })}</span>
      {mode === 'offline' && until && <span>{over ? t('pos.offline.errors.tooLong') : t('pos.offline.until', { time: time(until) })}</span>}
      {problem !== null && (signedOut
        ? <span>{t('pos.offline.signIn')} <Link to="/connexion" className="underline">{t('login.submit')}</Link></span>
        : <span>{problem instanceof Error ? problem.message : ''}</span>)}
    </Strip>
  )
}

function Strip({ tone, children }: { tone: string; children: React.ReactNode }) {
  return <div role="status" className={`flex flex-wrap items-center gap-x-4 gap-y-1 border-b px-5 py-2.5 text-sm print:hidden ${tone}`}>{children}</div>
}

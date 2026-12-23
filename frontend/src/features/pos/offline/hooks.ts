import { useEffect } from 'react'
import { useOrganisation } from '@/features/admin/api'
import { useAllowed, useServer } from '../server'
import { slot } from '../terminal'
import { refresh } from './link'
import { useOffline } from './store'

const REFRESH = 5 * 60_000

/** Coupé ou en train d'envoyer : c'est l'appareil qui répond. */
export const useIsOffline = () => useOffline((state) => state.mode !== 'online')

/** Garde la carte, le plan et la caisse de la personne qui sert, pour la prochaine coupure. */
export function useOfflineReady(active: boolean) {
  const { organisationId, establishmentId } = useOrganisation()
  const takes = useAllowed()('order.create')
  const server = useServer((state) => state.server?.id)
  const offline = useIsOffline()
  useEffect(() => {
    if (!active || !takes || offline || !establishmentId || !localStorage.getItem(slot(organisationId, establishmentId))) return
    // En cas d'échec, ce qui est déjà gardé reste valable ; l'essai suivant le remplacera.
    const run = () => void refresh(organisationId, establishmentId).catch(() => undefined)
    run()
    const timer = setInterval(run, REFRESH)
    return () => clearInterval(timer)
  }, [active, takes, server, offline, organisationId, establishmentId])
}

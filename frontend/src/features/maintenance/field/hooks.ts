import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useOrganisation } from '@/features/admin/api'
import { useMe } from '@/features/auth/api'
import { flush, refresh } from './sender'
import { played, useWork, type Where } from './store'

/** Personne et établissement à qui appartiennent les gestes ; vide si l'un manque ou sans le droit. */
export function useWhere(): Where | null {
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const userId = useMe().data?.id
  const works = canHere('work_order.execute')
  return useMemo(() => (establishmentId && userId && works ? { organisationId, establishmentId, userId } : null), [organisationId, establishmentId, userId, works])
}

/** Envoie la file, puis fait relire les écrans qui montrent ces ordres. */
export function useFlush() {
  const where = useWhere()
  const queryClient = useQueryClient()
  return useCallback(async () => {
    if (where && await flush(where)) await queryClient.invalidateQueries({ queryKey: ['org', where.organisationId] })
  }, [where, queryClient])
}

export function useMyWork() {
  const where = useWhere()
  const { copy, gestures, place } = useWork()
  const found = useQuery({
    queryKey: ['org', where?.organisationId, 'here', where?.establishmentId, 'maintenance/my-work-orders', where?.userId],
    queryFn: () => refresh(where!),
    enabled: !!where && !!place,
    retry: false,
  })
  const orders = useMemo(() => copy?.orders.map((o) => played(o, gestures, where?.userId ?? '')) ?? [], [copy, gestures, where])
  return { ...found, copy, orders, gestures }
}

export function useNow() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 20_000)
    return () => clearInterval(timer)
  }, [])
  return now
}

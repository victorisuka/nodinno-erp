import { create } from 'zustand'
import type { Me } from '@/features/auth/api'

/** Contexte actif uniquement, jamais de données métier. Propre à chaque onglet. */
export const useActiveOrganisation = create<{
  organisationId: string | null
  choose: (organisationId: string | null) => void
}>((set) => ({
  organisationId: null,
  choose: (organisationId) => set({ organisationId }),
}))

/** L'organisation choisie, ou la seule dont la personne est membre. */
export function useChosen(me: Me) {
  const organisationId = useActiveOrganisation((state) => state.organisationId)
  return me.organisations.length === 1
    ? me.organisations[0]
    : me.organisations.find((o) => o.organisation_id === organisationId)
}

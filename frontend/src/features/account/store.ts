import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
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

/**
 * Établissement actif par organisation, propre à l'onglet : deux onglets, deux contextes.
 * Gardé dans sessionStorage pour survivre à un rechargement ; le serveur revérifie l'accès.
 */
export const useActiveEstablishment = create<{
  byOrganisation: Record<string, string | null>
  chooseEstablishment: (organisationId: string, establishmentId: string | null) => void
}>()(
  persist(
    (set) => ({
      byOrganisation: {},
      chooseEstablishment: (organisationId, establishmentId) =>
        set((state) => ({
          byOrganisation: { ...state.byOrganisation, [organisationId]: establishmentId },
        })),
    }),
    {
      name: 'nodinno-etablissement',
      storage: createJSONStorage(() => sessionStorage),
      partialize: (state) => ({ byOrganisation: state.byOrganisation }),
    },
  ),
)

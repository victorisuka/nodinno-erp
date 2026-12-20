import { create } from 'zustand'

/** Contexte actif uniquement, jamais de données métier. Propre à chaque onglet. */
export const useActiveOrganisation = create<{
  organisationId: string | null
  choose: (organisationId: string | null) => void
}>((set) => ({
  organisationId: null,
  choose: (organisationId) => set({ organisationId }),
}))

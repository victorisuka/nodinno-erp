import { create } from 'zustand'
import { persist } from 'zustand/middleware'

/** Préférences d'affichage du menu, gardées sur l'appareil. Aucune donnée métier. */
export const useShell = create<{
  hidden: boolean
  open: Record<string, boolean>
  toggleHidden: () => void
  setOpen: (group: string, open: boolean) => void
}>()(
  persist(
    (set) => ({
      hidden: false,
      open: {},
      toggleHidden: () => set((state) => ({ hidden: !state.hidden })),
      setOpen: (group, open) => set((state) => ({ open: { ...state.open, [group]: open } })),
    }),
    { name: 'nodinno-menu' },
  ),
)

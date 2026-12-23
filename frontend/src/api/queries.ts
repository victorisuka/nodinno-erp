import type { DefaultOptions } from '@tanstack/react-query'
import { ApiError } from './client'

/**
 * `always` : une requête part même si le navigateur se dit hors ligne. Au point de vente, c'est
 * l'appareil qui répond ; ailleurs, la personne voit l'erreur au lieu d'un écran qui attend.
 */
export const queryDefaults: DefaultOptions = {
  queries: {
    networkMode: 'always',
    refetchOnReconnect: true,
    // Un refus du serveur (4xx) ne change pas en réessayant : on l'affiche aussitôt.
    retry: (failures, error) => !(error instanceof ApiError && error.status < 500) && failures < 3,
  },
  mutations: { networkMode: 'always' },
}

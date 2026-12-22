import { createContext } from 'react'

/** Vrai sous la navigation de l'application ; faux sur les écrans d'accès (connexion, invitation…). */
export const InShell = createContext(false)

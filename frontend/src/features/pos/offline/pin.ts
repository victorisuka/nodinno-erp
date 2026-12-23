import type { ServerSession } from '../server'
import { pinSlot } from './store'

/**
 * Changer de serveur sans réseau : seulement parmi ceux qui ont ouvert ce terminal en ligne depuis
 * qu'il est allumé (14.5). Le code n'est pas gardé, seulement de quoi le vérifier ; tout disparaît
 * à la fermeture de l'onglet, et cinq erreurs effacent la personne jusqu'au retour du réseau.
 */
type Known = { salt: string; proof: string; until: number; failures: number; session: ServerSession }
const LIFE = 12 * 3600_000
const MAX_FAILURES = 5
const ROUNDS = 310_000

const hex = (bytes: Uint8Array) => Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
const read = (): Record<string, Known> => JSON.parse(sessionStorage.getItem(pinSlot()) ?? '{}') as Record<string, Known>
const write = (known: Record<string, Known>) => sessionStorage.setItem(pinSlot(), JSON.stringify(known))

async function prove(pin: string, salt: string) {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveBits'])
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: new TextEncoder().encode(salt), iterations: ROUNDS }, key, 256)
  return hex(new Uint8Array(bits))
}

export async function learn(pin: string, entered: ServerSession) {
  const session = { ...entered, token: '' }
  if (!globalThis.crypto?.subtle) return // Hors HTTPS, le navigateur ne sait pas le faire sûrement.
  const salt = hex(crypto.getRandomValues(new Uint8Array(16)))
  const proof = await prove(pin, salt)
  write({ ...read(), [session.id]: { salt, proof, until: Date.now() + LIFE, failures: 0, session } })
}

export type Check = ServerSession | 'inconnu' | 'faux'

export async function check(id: string, pin: string): Promise<Check> {
  const known = read()
  const person = known[id]
  if (!person || person.until < Date.now()) return 'inconnu'
  if (await prove(pin, person.salt) === person.proof) {
    write({ ...known, [id]: { ...person, failures: 0 } })
    // Sans jeton : au retour du réseau, le PIN est redemandé (10.6).
    return person.session
  }
  if (person.failures + 1 >= MAX_FAILURES) delete known[id]
  else known[id] = { ...person, failures: person.failures + 1 }
  write(known)
  return known[id] ? 'faux' : 'inconnu'
}

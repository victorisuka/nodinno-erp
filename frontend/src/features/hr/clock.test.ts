// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { webcrypto } from 'node:crypto'
import { keepDevice, keepForLater, sync, waiting } from './clock'
import { sheetGroup, type Sheet } from './model'

beforeEach(() => { localStorage.clear(); vi.stubGlobal('crypto', webcrypto) })
afterEach(() => vi.unstubAllGlobals())

const base64 = (data: ArrayBuffer) => btoa(String.fromCharCode(...new Uint8Array(data)))

async function pair() {
  const algorithm = { name: 'RSA-OAEP', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }
  const keys = await webcrypto.subtle.generateKey(algorithm, true, ['encrypt', 'decrypt'])
  return { publicKey: base64(await webcrypto.subtle.exportKey('spki', keys.publicKey)), keys }
}

const entry = (id: string) => ({ number: 'S00001', code: '2580', kind: 'arrivee' as const, id, at: new Date('2026-01-05T07:00:00Z') })

test('hors ligne : le code n’est jamais lisible sur la tablette, le serveur seul le retrouve', async () => {
  const { publicKey, keys } = await pair()
  await keepForLater(publicKey, entry('a'))
  const kept = JSON.stringify({ ...localStorage })
  expect(kept).not.toContain('2580')
  expect(kept).not.toContain('S00001')
  const sealed = Uint8Array.from(atob(waiting()[0].sealed), (c) => c.charCodeAt(0))
  const text = new TextDecoder().decode(await webcrypto.subtle.decrypt('RSA-OAEP', keys.privateKey, sealed))
  expect(JSON.parse(text)).toEqual({ n: 'S00001', c: '2580', k: 'arrivee', t: '2026-01-05T07:00:00.000Z', i: 'a' })
})

test('envoi : ce qui est reçu ou refusé part, ce qui attend reste ; une panne ne perd rien', async () => {
  const { publicKey } = await pair()
  keepDevice('clé')
  document.cookie = 'csrftoken=x'
  for (const id of ['a', 'b', 'c']) await keepForLater(publicKey, entry(id))
  const reply = vi.fn().mockRejectedValueOnce(new TypeError('réseau'))
  vi.stubGlobal('fetch', reply)
  await expect(sync()).rejects.toThrow()
  expect(waiting()).toHaveLength(3)
  const done = [{ id: 'a', status: 'recu' }, { id: 'b', status: 'refuse' }, { id: 'c', status: 'attend' }]
  reply.mockResolvedValue(new Response(JSON.stringify(done), { status: 200 }))
  // Deux demandes en même temps : un seul envoi.
  expect(await Promise.all([sync(), sync()])).toEqual([1, 1])
  expect(reply).toHaveBeenCalledTimes(2)
  expect(waiting().map((w) => w.id)).toEqual(['c'])
})

test('feuilles : ce qui demande un regard vient avant ce qui se valide d’un geste', () => {
  const row = { status: 'ouverte', over: true, codes: [], undecided: false } as unknown as Sheet
  expect(sheetGroup(row)).toBe('ready')
  expect(sheetGroup({ ...row, codes: ['RETARD'] })).toBe('look')
  expect(sheetGroup({ ...row, over: false, codes: ['RETARD'] })).toBe('running')
  expect(sheetGroup({ ...row, status: 'validee', codes: ['RETARD'] })).toBe('done')
  expect(sheetGroup({ ...row, status: 'contestee' })).toBe('look')
})

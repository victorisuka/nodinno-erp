import { describe, expect, it } from 'vitest'
import { carried, money, purposeOf } from './campaigns'
import { signed } from './surveys'

describe('SMS et messages automatiques', () => {
  it('réduit un message à un seul texte pour le SMS', () => {
    const mail = { fr: { subject: 'Bonjour', fallbacks: { prenom: 'client' }, blocks: [{ kind: 'titre' as const, text: 'Noël' }, { kind: 'image' as const, text: 'Vue' }, { kind: 'texte' as const, text: 'au lac' }] } }
    expect(carried(mail, 'sms')).toEqual({ fr: { subject: '', fallbacks: { prenom: 'client' }, blocks: [{ kind: 'texte', text: 'Noël au lac' }] } })
    expect(carried(mail, 'email')).toBe(mail)
  })
  it('n’invente pas de coût', () => {
    expect(money(null, 'USD')).toBe('')
    expect(money('2.5', 'USD').replace(/\s/g, ' ')).toBe('2,50 USD')
  })
  it('demande l’accord du déclencheur', () => {
    expect([purposeOf('repas'), purposeOf('anniversaire'), purposeOf('retour')]).toEqual(['satisfaction', 'anniversaire', 'offres'])
  })
  it('donne son signe au score', () => {
    expect([signed(40), signed(-12), signed(0), signed(null)]).toEqual(['+40', '−12', '0', '–'])
  })
})

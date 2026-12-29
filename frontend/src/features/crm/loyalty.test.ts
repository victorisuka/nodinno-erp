import { describe, expect, it } from 'vitest'
import { figure, missing, percent, pointsOf, whole } from './loyalty'

describe('fidélité', () => {
  it('donne son signe au mouvement', () => {
    expect([pointsOf(444), pointsOf(-20), pointsOf(0)]).toEqual(['+444', '−20', '0'])
  })
  it('écrit les taux comme on les lit', () => {
    expect([percent('7.50'), percent('5.00'), figure('0.0500')]).toEqual(['7,5 %', '5 %', '0,05'])
  })
  it('dit ce qui manque pour le niveau suivant', () => {
    const next = { name: 'Argent', nights: 10, points: 1000 }
    expect(missing({ nights_year: 4, points_year: 1200, next })).toEqual({ nights: 6, points: 0 })
    expect(missing({ nights_year: 4, points_year: 0, next: { ...next, points: null } })).toEqual({ nights: 6, points: null })
    expect(missing({ nights_year: 30, points_year: 0, next: null })).toBeNull()
  })
  it('ne garde qu’un nombre entier', () => {
    expect([whole('12'), whole(''), whole('1,5')]).toEqual([12, null, null])
  })
})

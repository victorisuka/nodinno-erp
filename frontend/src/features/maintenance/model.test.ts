import { describe, expect, it } from 'vitest'
import { roomFlags, type OrderRow } from './model'

const room = { number: '101', today: '2026-12-24', occupied: false, do_not_disturb: false, out_of_service: false, back_on: null }
const block = (status: NonNullable<OrderRow['room_block']>['status']) => ({ status, start_date: '2026-12-24', end_date: null, answer: '', asked_at: '2026-12-24T08:00:00Z' })
const names = (row: Partial<OrderRow>) => roomFlags({ room, room_block: null, is_blocking: true, ...row }).map((f) => f.name)

describe('roomFlags', () => {
  it('ne dit « hors service » que si l’hébergement l’a accepté', () => {
    expect(names({})).toEqual(['toBlock'])
    expect(names({ room_block: block('conflit') })).toEqual(['asked'])
    expect(names({ room_block: block('bloquee'), room: { ...room, out_of_service: true } })).toEqual(['outOfService'])
    expect(names({ room_block: block('levee') })).toEqual([])
  })
  it('dit si la chambre est occupée, et si le client ne veut pas être dérangé', () => {
    expect(names({ is_blocking: false, room: { ...room, occupied: true } })).toEqual(['occupied'])
    expect(names({ is_blocking: false, room: { ...room, occupied: true, do_not_disturb: true } })).toEqual(['doNotDisturb'])
  })
  it('ne dit rien d’un lieu qui n’est pas une chambre, ni d’une copie ancienne', () => {
    expect(names({ room: null })).toEqual([])
    expect(names({ room: undefined })).toEqual([])
  })
})

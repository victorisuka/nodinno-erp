import { expect, test } from 'vitest'
import { gap } from './complaints'

const now = Date.parse('2026-12-29T12:00:00Z')

test.each([
  ['2026-12-29T12:08:30Z', { late: false, unit: 'minutes', count: 8 }],
  ['2026-12-29T11:59:50Z', { late: true, unit: 'minutes', count: 1 }],
  ['2026-12-29T09:30:00Z', { late: true, unit: 'hours', count: 2 }],
  ['2026-12-30T18:00:00Z', { late: false, unit: 'hours', count: 30 }],
  ['2026-12-25T12:00:00Z', { late: true, unit: 'days', count: 4 }],
])('le délai jusqu’à %s se dit simplement', (due, expected) => {
  expect(gap(due, now)).toEqual(expected)
})

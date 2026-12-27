import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type EmployeeRow = Schemas['EmployeeRow']
export type Employee = Schemas['Employee']
export type Place = Schemas['EmployeePlace']
export type Assignment = Schemas['HrAssignment']
export type Account = Schemas['EmployeeAccount']
export type Candidate = Schemas['EmployeeCandidate']
export type PrivateData = Schemas['EmployeePrivate']
export type Bank = Schemas['EmployeeBank']
export type BankList = Schemas['EmployeeBankList']
export type BankDetails = Schemas['EmployeeBankDetails']
export type PendingBank = Schemas['PendingBank']
export type Options = Schemas['HrOptions']
export type Department = Schemas['HrDepartment']
export type Position = Schemas['HrPosition']
export type Option = Schemas['HrOption']

export const useOptions = () => useHereQuery<Options>('hr/options')

export const fullName = (row: { first_name: string; last_name: string }) => `${row.first_name} ${row.last_name}`

/** Jour local, au format des champs de date. */
export function isoToday(now = new Date()) {
  const two = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`
}

/** Où en est une affectation : à venir, en cours ou terminée. */
export function phase(place: Pick<Place, 'starts_on' | 'ends_on'>, today = isoToday()) {
  if (place.starts_on > today) return 'coming'
  return place.ends_on && place.ends_on < today ? 'ended' : 'current'
}

export const PHASE_TONES: Record<ReturnType<typeof phase>, Tone> = { coming: 'info', current: 'good', ended: 'neutral' }

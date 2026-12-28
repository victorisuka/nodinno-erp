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

export type ContractRow = Schemas['HrContractRow']
export type Contract = Schemas['HrContract']
export type Terms = Schemas['HrContractVersion']
export type ContractOptions = Schemas['HrContractOptions']
export type Issue = Schemas['HrContractIssue']
export type Salary = Schemas['HrSalaryShown']
export type DocumentList = Schemas['EmployeeDocumentList']
export type Deadline = Schemas['HrDeadline']
export type SocialProfile = Schemas['SocialProfile']
export type SocialTopic = Schemas['SocialTopic']
export type Template = Schemas['HrTemplate']

export const KINDS = ['duree_indeterminee', 'duree_determinee', 'journalier', 'stage', 'apprentissage'] as const
export const END_REASONS = ['demission', 'licenciement', 'commun_accord', 'fin_essai', 'terme', 'retraite', 'deces', 'autre'] as const
export const CATEGORIES = ['diplome', 'attestation', 'identite', 'permis_travail', 'affiliation', 'discipline', 'autre'] as const

/** Un contrat signé qui n'a pas commencé reste « préparation » pour le serveur, « à venir » ici (3.4). */
export function contractPhase(row: Pick<Contract, 'status' | 'signed_on'>) {
  return row.status === 'preparation' && row.signed_on ? 'a_venir' : (row.status ?? 'preparation')
}

export const CONTRACT_TONES: Record<ReturnType<typeof contractPhase>, Tone> = {
  preparation: 'warning', a_venir: 'info', actif: 'good', suspendu: 'warning', termine: 'neutral', abandonne: 'neutral',
}

export const useContractOptions = () => useHereQuery<ContractOptions>('hr/contract-options')

const number = (value?: string) => (value ? value.replace(/\s/g, '').replace(',', '.') : null)

/** Corps envoyé : fonction, durée du travail et, seulement s'il est saisi, le salaire. */
export function termsBody(v: Record<string, string>) {
  return {
    position_id: v.position_id,
    category: v.category ?? '',
    weekly_hours: v.time_unit === 'heures' ? number(v.time) : null,
    weekly_days: v.time_unit === 'jours' ? number(v.time) : null,
    ...(v.salary_amount && { salary: { amount: number(v.salary_amount), currency: v.salary_currency, frequency: v.salary_frequency } }),
  }
}

export type Board = Schemas['PlanningBoard']
export type PlanningOptions = Schemas['PlanningOptions']
export type PlanningPerson = Schemas['PlanningPerson']
export type PlanningIssue = Schemas['PlanningIssue']
export type PlanningCheck = Schemas['PlanningCheck']
export type Shift = Schemas['HrShift']
export type Pattern = Schemas['ShiftPattern']
export type Loan = Schemas['Loan']
export type OwnSpace = Schemas['OwnSpace']
export type OwnFile = Schemas['OwnFile']
export type OwnWeek = Schemas['OwnWeek']

export const SCHEDULE_TONES: Record<Schemas['ScheduleVersion']['status'] & string, Tone> = { brouillon: 'warning', publie: 'good', remplace: 'neutral' }
export const LEVEL_TONES: Record<PlanningIssue['level'], Tone> = { blocage: 'critical', alerte: 'warning', avertissement: 'neutral' }

/** « lundi 05/01/2026 » ; la date reste au format de l'API jusqu'à `showDates`. */
export function dayName(day: string, weekday: 'long' | 'short' = 'long') {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('fr-FR', { weekday })
}

export const hours = (row: { starts: string; ends: string }) => `${row.starts}–${row.ends}`

export const patternText = (p: Pattern) => `${p.letter} · ${p.name} (${p.segments.map(hours).join(', ')})`

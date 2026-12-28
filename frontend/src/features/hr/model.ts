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

export type LeaveBoard = Schemas['LeaveBoard']
export type LeaveRow = Schemas['LeaveRequest']
export type LeaveDetail = Schemas['LeaveDetail']
export type LeaveBalance = Schemas['LeaveBalance']
export type BalanceList = Schemas['LeaveBalanceList']
export type BalanceRow = Schemas['LeaveBalanceRow']
export type Counter = LeaveBalance['counter']
export type Movement = Schemas['LeaveMovement']
export type OwnLeave = Schemas['OwnLeave']
export type OwnLeaveRow = Schemas['OwnLeaveRow']
export type LeavePreview = Schemas['LeavePreview']
export type AbsenceSettings = Schemas['AbsenceSettings']
export type AbsenceType = Schemas['AbsenceType']

export const PAYS = ['a_preciser', 'totalite', 'partie', 'non_paye'] as const
export const LEAVE_TONES: Record<NonNullable<LeaveRow['status']>, Tone> = { soumise: 'warning', a_revoir: 'info', approuvee: 'good', refusee: 'critical', annulee: 'neutral' }

/** Jours lisibles : « 4,5 », « 6 ». */
export const days = (value: string | number | null | undefined) => Number(value ?? 0).toLocaleString('fr-FR', { maximumFractionDigits: 2 })

/** Tous les jours du mois qui commence ce jour-là. */
export function monthDays(month: string) {
  const [year, number] = month.split('-').map(Number)
  return Array.from({ length: new Date(year, number, 0).getDate() }, (_, i) => `${month.slice(0, 8)}${String(i + 1).padStart(2, '0')}`)
}

/** Mois voisin, « 2026-07 ». */
export function shiftMonth(month: string, step: number) {
  const [year, number] = month.split('-').map(Number)
  const next = new Date(year, number - 1 + step, 1)
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`
}

export type Sheet = Schemas['Timesheet']
export type SheetWeek = Schemas['WeekSheets']
export type SheetCode = Sheet['codes'][number]
export type EntryKind = Sheet['entries'][number]['kind']
export type AttendanceBoard = Schemas['Attendance']
export type OwnTime = Schemas['OwnTime']
export type WeekHours = Schemas['WeekHours']
export type PersonHours = Schemas['PersonHours']
export type HourRates = Schemas['Rates']
export type ClockTerminal = Schemas['ClockTerminal']
export type PairingCode = Schemas['PairingCode']
export type ClockPlace = Schemas['ClockPlace']
export type ClockPerson = Schemas['ClockPerson']

export const SHEET_TONES: Record<Sheet['status'], Tone> = { ouverte: 'neutral', validee: 'good', contestee: 'critical' }
export const PRESENCE_TONES: Record<AttendanceBoard['departments'][number]['people'][number]['state'], Tone> = {
  attendu: 'neutral', en_retard: 'critical', present: 'good', en_pause: 'info', parti: 'neutral', non_venu: 'critical', absent: 'neutral',
}
/** Un pointage manque : la journée ne se valide pas avant d'être complétée. */
export const isIncomplete = (row: Sheet) => row.codes.includes('DEPART_MANQUANT') || row.codes.includes('ARRIVEE_MANQUANTE')

/** Où ranger une journée : à regarder d'abord, à valider d'un geste, en cours, ou faite. */
export function sheetGroup(row: Sheet) {
  if (row.status === 'contestee') return 'look'
  if (row.status === 'validee') return 'done'
  if (!row.over) return 'running'
  return row.codes.length > 0 || row.undecided ? 'look' : 'ready'
}
export const sheetKey = (row: Sheet) => ({ employee_id: row.employee_id, department_id: row.department_id, day: row.day })

export type PayrollPeriods = Schemas['PayrollPeriodList']
export type PayrollPeriod = Schemas['PayrollPeriod']
export type PayrollDetail = Schemas['PayrollPeriodDetail']
export type PayrollMissing = Schemas['PayrollMissing']
export type PayrollPerson = Schemas['PayrollPerson']
export type PayrollItem = Schemas['PayrollItem']
export type PayrollExport = Schemas['PayrollExport']
export type PayrollEntry = Schemas['PayrollEntry']
export type PayrollEntryOptions = Schemas['PayrollEntryOptions']
export type PayrollRubric = Schemas['PayrollRubric']
export type PayrollCodes = Schemas['PayrollCodeList']

export const PERIOD_TONES: Record<NonNullable<PayrollPeriod['status']>, Tone> = { ouverte: 'info', en_controle: 'warning', cloturee: 'good', exportee: 'good' }
export const ENTRY_TONES: Record<NonNullable<PayrollEntry['status']>, Tone> = { proposee: 'warning', approuvee: 'good', refusee: 'critical', annulee: 'neutral' }
export const ENTRY_STATUSES = ['proposee', 'approuvee', 'refusee', 'annulee'] as const
export const RUBRIC_KINDS = ['prime', 'indemnite', 'acompte', 'avance', 'retenue'] as const

/** Dernier jour du mois de cette date : la fin habituelle d'une période de paie. */
export function monthEnd(day: string) {
  const [year, month] = day.split('-').map(Number)
  return `${day.slice(0, 8)}${String(new Date(year, month, 0).getDate()).padStart(2, '0')}`
}

/** Ce qui manque, par service puis par personne. */
export function missingByPlace(rows: PayrollMissing[]) {
  const places = new Map<string, Map<string, PayrollMissing[]>>()
  for (const row of rows) {
    const people = places.get(row.department) ?? new Map<string, PayrollMissing[]>()
    places.set(row.department, people)
    people.set(row.employee_id, [...(people.get(row.employee_id) ?? []), row])
  }
  return [...places].sort(([a], [b]) => a.localeCompare(b, 'fr')).map(([department, people]) => ({ department, people: [...people.values()] }))
}

export type Training = Schemas['Training']
export type TrainingOptions = Schemas['TrainingOptions']
export type TrainingSession = Schemas['TrainingSession']
export type Certificate = Schemas['Certificate']
export type SkillsMatrix = Schemas['SkillsMatrix']
export type SkillState = Schemas['SkillStateEnum']
export type IssuedItem = Schemas['IssuedItem']
export type IssuedItemList = Schemas['IssuedItemList']
export type Uniform = Schemas['HeldUniform']
export type JourneyRow = Schemas['JourneyRow']
export type Journey = Schemas['Journey']
export type JourneyTask = Schemas['JourneyTask']
export type JourneySteps = Schemas['JourneySteps']
export type JourneyStep = Schemas['JourneyStep']
export type DeparturePreview = Schemas['DeparturePreview']

export const SKILL_TONES: Record<SkillState, Tone> = { valable: 'good', bientot: 'warning', expiree: 'critical', manquante: 'critical' }
export const JOURNEY_TONES: Record<JourneyRow['status'], Tone> = { annonce: 'info', en_cours: 'warning', termine: 'good', annule: 'neutral' }
export const JOURNEY_KINDS = ['arrivee', 'depart'] as const
export const TASK_OWNERS = ['rh', 'chef', 'personne'] as const
export const ACCESS_ENDS = ['fin_journee', 'immediat'] as const

export type OwnSwap = Schemas['OwnSwap']
export type ShiftSwap = Schemas['ShiftSwap']
export type SwapList = Schemas['SwapList']
export type SwapCheck = Schemas['SwapCheck']
export type SwapColleague = Schemas['SwapColleague']
export type OwnShift = Schemas['OwnShift']
export type NeedProposal = Schemas['NeedProposal']
export type NeedReason = Schemas['NeedReason']
export type NeedSource = Schemas['NeedSourceEnum']
export type StaffingRule = Schemas['StaffingRule']
export type StaffingRules = Schemas['StaffingRules']
export type TipDesk = Schemas['TipDesk']
export type TipPool = Schemas['TipPool']
export type TipPending = Schemas['TipPending']
export type HrReport = Schemas['HrReport']

export const SWAP_TONES: Record<ShiftSwap['status'], Tone> = { proposee: 'info', acceptee: 'warning', validee: 'good', refusee: 'critical', retiree: 'neutral', expiree: 'neutral' }
export const TIP_TONES: Record<TipPool['status'], Tone> = { calculee: 'warning', repartie: 'good' }
export const TIP_METHODS = ['individuelle', 'heures', 'heures_ponderees'] as const
export const EVENT_TEAMS = ['salle', 'cuisine', 'technique', 'hebergement'] as const
/** Ce que la personne a tapé, prêt pour le serveur. */
export const typedNumber = (value: string) => value.replace(/\s/g, '').replace(',', '.')

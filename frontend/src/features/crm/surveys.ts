import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Survey = Schemas['Survey']
export type Variant = Schemas['VariantEnum']
export type Theme = Schemas['SurveyTheme']
export type Results = Schemas['SurveyResults']
export type Answer = Schemas['SurveyResponse']
export type Review = Schemas['GuestReview']
export type PlatformRow = Schemas['ReviewPlatform']
export type ReviewLine = Schemas['ReviewImportLine']
export type PublicSurvey = Schemas['PublicSurvey']

export const VARIANTS: Variant[] = ['sejour', 'repas', 'evenement']
export const SURVEY_TONES = { brouillon: 'neutral', actif: 'good', archive: 'warning' } as const
export const noThemes = (): Theme[] => [0, 1, 2].map(() => ({ fr: '', en: '' }))
export const SCORES = Array.from({ length: 11 }, (_, n) => n)
export const NOTES = [1, 2, 3, 4, 5]

/** « +40 » : un score se lit avec son signe. */
export const signed = (score: number | null) => (score === null ? '–' : score > 0 ? `+${score}` : String(score).replace('-', '−'))
export const decimal = (value: number) => value.toLocaleString('fr-FR', { maximumFractionDigits: 1 })

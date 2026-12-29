import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Overview = Schemas['ConsentOverview']
export type Question = Schemas['ConsentQuestion']
export type Channel = Schemas['ConsentChannelEnum']
export type Purpose = Schemas['ConsentPurposeEnum']
export type State = Schemas['ConsentStateEnum']
export type Answer = Schemas['ConsentAnswerEnum']
export type JournalRow = Schemas['ConsentJournal']
export type SuppressionRow = Schemas['Suppression']
export type TextRow = Schemas['ConsentText']
export type Texts = Schemas['CrmTexts']
export type ImportLine = Schemas['ConsentImportLine']
export type Preferences = Schemas['PublicPreferences']
export type Page<T> = { count: number; next: string | null; results: T[] }

export const FAMILIES: Schemas['PreferenceFamilyEnum'][] = ['chambre', 'literie', 'restauration', 'communication', 'transport']
export const CHANNELS: Channel[] = ['email', 'sms', 'messagerie', 'appel']
export const PURPOSES: Purpose[] = ['offres', 'anniversaire', 'satisfaction']
export const DECISIONS = ['accord', 'refus', 'retrait'] as const
export const METHODS = ['tablette', 'papier', 'telephone', 'reception', 'pre_enregistrement', 'lien', 'import', 'fusion', 'anonymisation', 'plainte', 'stop'] as const

export const STATE_TONES: Record<State, 'neutral' | 'info' | 'good' | 'warning' | 'critical'> = {
  aucun: 'neutral', accord: 'good', refus: 'neutral', retrait: 'critical', oppose: 'critical', a_renouveler: 'warning',
}

/** Une réponse par texte, contact et canal ; sans entrée, le client n'a pas répondu. */
export type Answers = Record<string, Answer>
type Asked = { text_id: string; choices: { contact_id: string; channel: string }[] }

export const keyOf = (textId: string, contactId: string, channel: string) => `${textId}/${contactId}/${channel}`

/** Réponses aux seules questions affichées : un changement de langue change de texte. */
export function toSend<Q extends Asked>(questions: Q[], answers: Answers) {
  return questions.flatMap((q) => q.choices.flatMap((c) => {
    const decision = answers[keyOf(q.text_id, c.contact_id, c.channel)]
    return decision ? [{ text_id: q.text_id, contact_id: c.contact_id, channel: c.channel as Q['choices'][number]['channel'], decision }] : []
  }))
}

export const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
export const dayOf = (value: string) => new Date(value).toLocaleDateString('fr-FR')

export type Birthday = NonNullable<Schemas['CustomerTastes']['birthday']>
export const complete = (value: Partial<Birthday>): Birthday | null => (value.day && value.month ? { day: value.day, month: value.month } : null)
export const monthName = (month: number, language: string) => new Date(2000, month - 1, 1).toLocaleDateString(language === 'en' ? 'en-GB' : 'fr-FR', { month: 'long' })

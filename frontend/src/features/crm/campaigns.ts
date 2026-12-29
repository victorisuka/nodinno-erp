import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'

type Schemas = components['schemas']
export type Contents = Schemas['MailContents']
export type Content = Schemas['MailContent']
export type Block = Schemas['MailBlock']
export type Campaign = Schemas['Campaign']
export type CampaignRow = Schemas['CampaignRow']
export type CampaignOptions = Schemas['CampaignOptions']
export type CampaignReport = Schemas['CampaignReport']
export type Audience = Schemas['CampaignAudience']
export type Status = Schemas['CampaignStatusEnum']
export type Template = Schemas['MailTemplate']
export type TemplateRow = Schemas['MailTemplateRow']
export type Sender = Schemas['MailSender']
export type Language = keyof Contents

export const LANGUAGES: Language[] = ['fr', 'en']
export const KINDS: Block['kind'][] = ['titre', 'texte', 'bouton', 'image']
export const STATUSES: Status[] = ['brouillon', 'a_approuver', 'programmee', 'en_cours', 'suspendue', 'terminee', 'arretee']
export const STEPS = ['vises', 'joignables', 'avec_accord', 'sous_plafond', 'retenus'] as const
export const TONES: Record<Status, Tone> = {
  brouillon: 'neutral', a_approuver: 'warning', programmee: 'info', en_cours: 'info', suspendue: 'critical', terminee: 'good', arretee: 'neutral',
}
/** Champs qu'un message peut citer ; vrai : un texte de remplacement est obligatoire. */
export const FIELDS: Record<string, boolean> = { prenom: true, etablissement: false, dernier_passage: true, code: false }

export const emptyContent = (): Content => ({ subject: '', blocks: [{ kind: 'texte', text: '' }], fallbacks: {} })

/** Champs cités qui peuvent manquer chez un client. */
export function toReplace(content: Content): string[] {
  const text = [content.subject, ...content.blocks.map((b) => b.text)].join(' ')
  return Object.keys(FIELDS).filter((name) => FIELDS[name] && text.includes(`{${name}}`))
}

/** Déplace un bloc d'un rang ; au bord, rien ne bouge. */
export function moved(blocks: Block[], rank: number, by: -1 | 1): Block[] {
  const to = rank + by
  if (to < 0 || to >= blocks.length) return blocks
  const next = [...blocks]
  ;[next[rank], next[to]] = [next[to], next[rank]]
  return next
}

/** Changer la nature d'un bloc garde son texte. */
export const turned = (block: Block, kind: Block['kind']): Block => ({
  kind, text: block.text, ...(kind === 'bouton' && { url: block.url ?? '' }), ...(kind === 'image' && { image_id: block.image_id ?? null }),
})

/** Pourcentage lisible ; rien à diviser : pas de pourcentage. */
export const share = (part: number, whole: number) =>
  (whole ? `${((100 * part) / whole).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} %` : '')

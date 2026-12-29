import { useMutation } from '@tanstack/react-query'
import { useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { emptyContent, FIELDS, KINDS, LANGUAGES, moved, toReplace, turned, type Block, type Content, type Contents, type Language, type SendChannel } from './campaigns'

/** Le message, langue par langue : un objet et des blocs. Aucun code HTML ne se saisit (7.4). */
export function MessageEditor({ channel = 'email', contents, onChange, language, onLanguage }: {
  channel?: SendChannel; contents: Contents; onChange: (contents: Contents) => void; language: Language; onLanguage: (language: Language) => void
}) {
  const { t } = useTranslation()
  const content = contents[language]
  const set = (next: Content) => onChange({ ...contents, [language]: next })
  const setBlock = (rank: number, block: Block) => content && set({ ...content, blocks: content.blocks.map((b, i) => (i === rank ? block : b)) })
  const drop = () => {
    if (!window.confirm(t('campaigns.dropLanguageConfirm'))) return
    onChange(Object.fromEntries(Object.entries(contents).filter(([code]) => code !== language)))
  }
  return (
    <div className="space-y-4">
      <div role="group" aria-label={t('campaigns.languages')} className="flex flex-wrap gap-2">
        {LANGUAGES.map((code) => (
          <Button key={code} aria-pressed={code === language} variant={code === language ? 'primary' : 'secondary'} onClick={() => onLanguage(code)}>
            {t(`languages.${code}`)}{!contents[code] && ` (${t('campaigns.notWritten')})`}
          </Button>
        ))}
      </div>
      {!content && <Button onClick={() => set(emptyContent())}>{t('campaigns.writeLanguage', { language: t(`languages.${language}`) })}</Button>}
      {content && (
        <>
          {channel === 'sms' ? <TextWithFields label={t('campaigns.smsText')} text={content.blocks[0]?.text ?? ''} rows={5} onChange={(text) => set({ ...content, blocks: [{ kind: 'texte', text }] })} /> : <>
          <Field label={t('campaigns.subject')} value={content.subject} maxLength={150} autoComplete="off" onChange={(e) => set({ ...content, subject: e.target.value })} />
          <ol className="space-y-3">
            {content.blocks.map((block, rank) => (
              // Le rang suffit : un bloc n'a pas d'autre identité et chaque champ est contrôlé.
              <BlockEditor key={rank} block={block} rank={rank} last={rank === content.blocks.length - 1} onChange={(next) => setBlock(rank, next)}
                onMove={(by) => set({ ...content, blocks: moved(content.blocks, rank, by) })}
                onRemove={() => set({ ...content, blocks: content.blocks.filter((_, i) => i !== rank) })} />
            ))}
          </ol>
          <div className="flex flex-wrap gap-2">
            {KINDS.map((kind) => <Button key={kind} disabled={content.blocks.length >= 20} onClick={() => set({ ...content, blocks: [...content.blocks, turned({ kind, text: '' }, kind)] })}>{t(`campaigns.add.${kind}`)}</Button>)}
          </div>
          </>}
          <p className="text-sm text-neutral-600">{t('campaigns.fieldsHelp')}</p>
          {toReplace(content).map((name) => (
            <Field key={name} label={t('campaigns.fallback', { field: t(`campaigns.fields.${name}`) })} value={content.fallbacks?.[name] ?? ''} maxLength={60} autoComplete="off"
              onChange={(e) => set({ ...content, fallbacks: { ...content.fallbacks, [name]: e.target.value } })} />
          ))}
          {Object.keys(contents).length > 1 && <Button onClick={drop}>{t('campaigns.dropLanguage', { language: t(`languages.${language}`) })}</Button>}
        </>
      )}
    </div>
  )
}

function BlockEditor({ block, rank, last, onChange, onMove, onRemove }: {
  block: Block; rank: number; last: boolean; onChange: (block: Block) => void; onMove: (by: -1 | 1) => void; onRemove: () => void
}) {
  const { t } = useTranslation()
  const n = rank + 1
  return (
    <li className="space-y-3 rounded border border-neutral-200 p-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <Select label={t('campaigns.block', { n })} value={block.kind} onChange={(e) => onChange(turned(block, e.target.value as Block['kind']))}>
          {KINDS.map((kind) => <option key={kind} value={kind}>{t(`campaigns.kinds.${kind}`)}</option>)}
        </Select>
        <div className="flex flex-wrap gap-2">
          <Button disabled={rank === 0} aria-label={t('campaigns.upOne', { n })} onClick={() => onMove(-1)}>{t('campaigns.up')}</Button>
          <Button disabled={last} aria-label={t('campaigns.downOne', { n })} onClick={() => onMove(1)}>{t('campaigns.down')}</Button>
          <Button aria-label={t('campaigns.removeOne', { n })} onClick={onRemove}>{t('campaigns.remove')}</Button>
        </div>
      </div>
      <TextWithFields label={t(`campaigns.texts.${block.kind}`)} text={block.text} rows={block.kind === 'texte' ? 5 : 1} fields={block.kind !== 'image'} onChange={(text) => onChange({ ...block, text })} />
      {block.kind === 'bouton' && <Field label={t('campaigns.url')} type="url" placeholder="https://" value={block.url ?? ''} maxLength={1000} onChange={(e) => onChange({ ...block, url: e.target.value })} />}
      {block.kind === 'image' && <ImageField chosen={!!block.image_id} onChoose={(image_id) => onChange({ ...block, image_id })} />}
    </li>
  )
}

function TextWithFields({ label, text, rows, fields = true, onChange }: { label: string; text: string; rows: number; fields?: boolean; onChange: (text: string) => void }) {
  const { t } = useTranslation()
  const id = useId()
  const area = useRef<HTMLTextAreaElement>(null)
  const insert = (name: string) => {
    const at = area.current?.selectionStart ?? text.length
    onChange(`${text.slice(0, at)}{${name}}${text.slice(at)}`)
  }
  return (
    <>
      <div className="space-y-1.5">
        <label htmlFor={id} className="block text-sm font-medium text-neutral-700">{label}</label>
        <textarea ref={area} id={id} className={`control ${rows > 1 ? 'min-h-32' : 'min-h-11'}`} rows={rows} maxLength={4000} value={text} onChange={(e) => onChange(e.target.value)} />
      </div>
      {fields && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {t('campaigns.insert')}
          {Object.keys(FIELDS).map((name) => <button key={name} type="button" className="underline" onClick={() => insert(name)}>{t(`campaigns.fields.${name}`)}</button>)}
        </p>
      )}
    </>
  )
}

function ImageField({ chosen, onChoose }: { chosen: boolean; onChoose: (id: string) => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [name, setName] = useState('')
  const send = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData()
      form.set('file', file)
      return upload<components['schemas']['MailImage']>('crm/mail-images', { organisationId, establishmentId }, form)
    },
    onSuccess: (image) => { setName(image.name); onChoose(image.id) },
  })
  return (
    <div className="space-y-2">
      <Field label={t(chosen ? 'campaigns.changeImage' : 'campaigns.chooseImage')} type="file" accept="image/png,image/jpeg" disabled={send.isPending}
        onChange={(e) => { const file = e.target.files?.[0]; if (file) send.mutate(file) }} />
      {chosen && <p className="text-sm" role="status">{t('campaigns.imageReady', { name })}</p>}
      <ErrorMessage error={send.error} />
    </div>
  )
}

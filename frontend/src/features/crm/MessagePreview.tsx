import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import type { Content, Language, SendChannel } from './campaigns'

type Shown = components['schemas']['MailPreview']
export type Offered = { offer: string; offer_conditions: string; offer_until: string | null }
const PAUSE = 500

/** Le message comme le client le lira, avec les mentions ajoutées par Nodinno. */
export function MessagePreview({ channel = 'email', trigger = '', purpose, language, content, offer, code = '' }: {
  channel?: SendChannel; trigger?: string; purpose: string; language: Language; content: Content; offer?: Offered; code?: string
}) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const text = JSON.stringify({ channel, trigger, purpose, language, content, code, ...offer })
  const [asked, setAsked] = useState(text)
  useEffect(() => {
    const timer = setTimeout(() => setAsked(text), PAUSE)
    return () => clearTimeout(timer)
  }, [text])
  const shown = useQuery({
    queryKey: ['org', organisationId, 'here', establishmentId, 'mail-preview', asked],
    queryFn: () => request<Shown>('crm/mail-preview', { method: 'POST', body: JSON.parse(asked), organisationId, establishmentId }),
    placeholderData: (previous) => previous,
    retry: false,
  })
  if (shown.error) return <ErrorMessage error={shown.error} />
  if (channel === 'sms') return <SmsPreview sms={shown.data?.sms ?? null} />
  return (
    <div className="space-y-2">
      <p><span className="text-sm text-neutral-600">{t('campaigns.subject')}</span><strong className="block">{shown.data?.subject || '–'}</strong></p>
      {/* `sandbox` vide : ni script, ni formulaire, ni lien suivi. */}
      <iframe title={t('campaigns.preview')} sandbox="" srcDoc={shown.data?.html ?? ''} className="h-[32rem] w-full rounded border border-neutral-200 bg-white" />
      <p className="text-sm text-neutral-600">{t('campaigns.previewHelp')}</p>
    </div>
  )
}

/** Le texte exact et ce qu’il coûte en SMS ; la lettre qui réduit la limite est nommée (7.4). */
function SmsPreview({ sms }: { sms: Shown['sms'] }) {
  const { t } = useTranslation()
  if (!sms) return null
  return (
    <div className="space-y-2">
      <p className="rounded-2xl bg-neutral-100 p-4 whitespace-pre-line [overflow-wrap:anywhere]">{sms.text}</p>
      <p role="status" className={sms.parts > 1 ? 'text-amber-800' : undefined}>{t('campaigns.smsSize', { characters: sms.characters, count: sms.parts })}</p>
      {sms.culprits && <p className="text-sm text-amber-800">{t('campaigns.smsCulprits', { letters: [...sms.culprits].join(' '), limit: sms.limit })}</p>}
      <p className="text-sm text-neutral-600">{t('campaigns.smsHelp')}</p>
    </div>
  )
}

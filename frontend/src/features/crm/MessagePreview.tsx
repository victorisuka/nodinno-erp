import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import type { Content, Language } from './campaigns'

type Shown = components['schemas']['MailPreview']
export type Offered = { offer: string; offer_conditions: string; offer_until: string | null }
const PAUSE = 500

/** Le message comme le client le lira, avec les mentions ajoutées par Nodinno. */
export function MessagePreview({ purpose, language, content, offer, code = '' }: {
  purpose: string; language: Language; content: Content; offer?: Offered; code?: string
}) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const text = JSON.stringify({ purpose, language, content, code, ...offer })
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
  return (
    <div className="space-y-2">
      <p><span className="text-sm text-neutral-600">{t('campaigns.subject')}</span><strong className="block">{shown.data?.subject || '–'}</strong></p>
      {/* `sandbox` vide : ni script, ni formulaire, ni lien suivi. */}
      <iframe title={t('campaigns.preview')} sandbox="" srcDoc={shown.data?.html ?? ''} className="h-[32rem] w-full rounded border border-neutral-200 bg-white" />
      <p className="text-sm text-neutral-600">{t('campaigns.previewHelp')}</p>
    </div>
  )
}

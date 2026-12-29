import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle } from '@/components/ui'
import { LANGUAGES, type Campaign, type Language, type Trigger } from './campaigns'
import { MessagePreview } from './MessagePreview'

/** Le message tel qu’il est écrit, langue par langue. */
export function MessageCard({ c, trigger }: { c: Campaign; trigger?: Trigger }) {
  const { t } = useTranslation()
  const written = LANGUAGES.filter((code) => c.contents[code])
  const [language, setLanguage] = useState<Language>(c.contents[c.language as Language] ? (c.language as Language) : written[0])
  const content = c.contents[language]
  return (
    <section className="space-y-3">
      <CardTitle action={written.length > 1 && (
        <div className="flex gap-2">{written.map((code) => <Button key={code} aria-pressed={code === language} variant={code === language ? 'primary' : 'secondary'} onClick={() => setLanguage(code)}>{t(`languages.${code}`)}</Button>)}</div>
      )}>{t('campaigns.message')}</CardTitle>
      {content ? <MessagePreview channel={c.channel} trigger={trigger} purpose={c.purpose} language={language} content={content} code={c.code}
        offer={{ offer: c.offer, offer_conditions: c.offer_conditions, offer_until: c.offer_until }} /> : <p>{t('campaigns.notWritten')}</p>}
    </section>
  )
}

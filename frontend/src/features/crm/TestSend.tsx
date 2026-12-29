import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { LANGUAGES, type Campaign, type Language } from './campaigns'

/** S’envoyer le message, à l’adresse ou au numéro de son compte. */
export function TestSend({ c, path }: { c: Campaign; path: string }) {
  const { t } = useTranslation()
  const test = useOrgMutation<{ sent_to: string }, Language>((language) => ({ path: `${path}/test`, here: true, body: { language }, reads: true }))
  return (
    <div className="space-y-2">
      <p className="text-sm text-neutral-600">{t(c.channel === 'sms' ? 'campaigns.testSmsHelp' : 'campaigns.testHelp')}</p>
      <div className="flex flex-wrap gap-2">
        {LANGUAGES.filter((code) => c.contents[code]).map((code) => <Button key={code} disabled={test.isPending} onClick={() => test.mutate(code)}>{t('campaigns.test', { language: t(`languages.${code}`) })}</Button>)}
      </div>
      {test.data && <p role="status">{t('campaigns.tested', { to: test.data.sent_to })}</p>}
      <ErrorMessage error={test.error} />
    </div>
  )
}

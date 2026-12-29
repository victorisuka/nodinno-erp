import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import type { Sender } from './campaigns'
import { moment } from './model'

/** Adresse d'envoi des campagnes : rien ne part sans domaine vérifié (7.7). */
export function SenderSettings() {
  const { t } = useTranslation()
  const sender = useHereQuery<Sender>('crm/mail-sender')
  // Version 0 : rien n'est encore réglé.
  const row = sender.data?.version ? sender.data : undefined
  const save = useOrgMutation<Sender, FormData>((form) => ({
    path: 'crm/mail-sender', method: 'PUT', here: true,
    body: { address: form.get('address'), reply_to: form.get('reply_to'), dkim_selector: form.get('dkim_selector'), version: row?.version ?? 0 },
  }))
  const verify = useOrgMutation<Sender>(() => ({ path: 'crm/mail-sender/verify', here: true }))
  if (sender.isPending) return null
  return (
    <section className="space-y-4">
      <CardTitle action={row && <Badge tone={row.verified_at ? 'good' : 'warning'}>{t(row.verified_at ? 'campaigns.sender.verified' : 'campaigns.sender.unverified')}</Badge>}>{t('campaigns.sender.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('campaigns.sender.help')}</p>
      <form key={row?.version ?? 0} className="form-grid" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)) }}>
        <Field name="address" type="email" label={t('campaigns.sender.address')} required defaultValue={row?.address} autoComplete="off" />
        <Field name="reply_to" type="email" label={t('campaigns.sender.replyTo')} defaultValue={row?.reply_to} autoComplete="off" />
        <Field name="dkim_selector" label={t('campaigns.sender.selector')} required maxLength={63} defaultValue={row?.dkim_selector} autoComplete="off" />
        <Button type="submit" disabled={save.isPending}>{t('profile.save')}</Button>
      </form>
      <ErrorMessage error={sender.error ?? save.error} />
      {row && (
        <>
          <h3 className="font-medium">{t('campaigns.sender.records')}</h3>
          <ul className="divide-y">
            {row.records.map((record) => (
              <li key={record.check} className="space-y-1 py-2">
                <p className="flex flex-wrap items-center gap-2"><strong>{t(`campaigns.sender.checks.${record.check}`)}</strong>
                  {row.checked_at && <Badge tone={record.ok ? 'good' : 'critical'}>{t(record.ok ? 'campaigns.sender.found' : 'campaigns.sender.missing')}</Badge>}</p>
                <p className="text-sm">TXT <code className="break-all">{record.name}</code></p>
                <p className="text-sm">{record.value ? <code className="break-all">{record.value}</code> : t('campaigns.sender.fromProvider')}</p>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" disabled={verify.isPending} onClick={() => verify.mutate(undefined)}>{t('campaigns.sender.verify')}</Button>
            {row.checked_at && <span className="text-sm text-neutral-600">{t('campaigns.sender.checkedOn', { date: moment(row.checked_at) })}</span>}
          </div>
          <ErrorMessage error={verify.error} />
        </>
      )}
    </section>
  )
}

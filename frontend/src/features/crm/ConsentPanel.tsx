import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Collect } from './Collect'
import { PURPOSES, STATE_TONES, dayOf, type Channel, type Overview, type Purpose } from './model'

type Visit = { source_module: string; source_ref: string }
type Target = { contact_id: string; channel: Channel; purpose: Purpose }

/** Ce que le client accepte de recevoir, et les gestes de la réception (E237). */
export function ConsentPanel({ customerId, visit }: { customerId: string; visit?: Visit }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const allowed = canHere('contact_consent.view')
  const collects = canHere('contact_consent.create')
  const [asking, setAsking] = useState(false)
  const [message, setMessage] = useState('')
  const base = `crm/profiles/${customerId}/consents`
  const shown = useHereQuery<Overview>(visit ? `${base}?${new URLSearchParams(visit)}` : base, allowed)
  const withdraw = useOrgMutation<null, Target[] | null>((targets) => ({ path: `${base}/withdraw`, here: true, body: targets ? { targets } : {} }), () => setMessage(t('crm.withdrawn')))
  const link = useOrgMutation<{ email: string }>(() => ({ path: `${base}/link`, here: true }), (data) => setMessage(t('crm.linkSent', { email: data.email })))
  const pass = useOrgMutation(() => ({ path: `${base}/pass`, here: true, body: visit }))
  if (!allowed || !shown.data) return null
  const { contacts, to_ask: toAsk } = shown.data
  const start = () => { setMessage(''); setAsking(true) }
  return (
    <section className="space-y-3">
      <CardTitle action={toAsk && <Badge tone="info">{t('crm.toAsk')}</Badge>}>{t('crm.title')}</CardTitle>
      {message && <p role="status">{message}</p>}
      {contacts.length === 0 && <p className="text-sm">{t('crm.noContact')}</p>}
      {contacts.map((contact) => (
        <div key={contact.contact_id} className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="pb-1 text-left font-medium">{contact.value}</caption>
            <thead>
              <tr className="text-left"><th scope="col">{t('crm.channel')}</th>{PURPOSES.map((p) => <th key={p} scope="col">{t(`preferences.purposes.${p}`)}</th>)}</tr>
            </thead>
            <tbody>
              {[...new Set(contact.lines.map((l) => l.channel))].map((channel) => (
                <tr key={channel} className="border-t">
                  <th scope="row" className="font-normal">{t(`preferences.channels.${channel}`)}</th>
                  {PURPOSES.map((purpose) => {
                    const line = contact.lines.find((l) => l.channel === channel && l.purpose === purpose)
                    if (!line) return <td key={purpose} />
                    return (
                      <td key={purpose} className="py-1.5 align-top">
                        <Badge tone={STATE_TONES[line.state]}>{t(`crm.states.${line.state}`)}</Badge>
                        {line.since && <span className="block text-xs text-neutral-600">{t('crm.since', { date: dayOf(line.since), method: t(`crm.methods.${line.method}`) })}</span>}
                        {collects && line.state === 'accord' && (
                          <button type="button" className="text-xs underline" disabled={withdraw.isPending}
                            aria-label={t('crm.withdrawNamed', { purpose: t(`preferences.purposes.${purpose}`), channel: t(`preferences.channels.${channel}`) })}
                            onClick={() => { setMessage(''); withdraw.mutate([{ contact_id: contact.contact_id, channel, purpose }]) }}>{t('crm.withdraw')}</button>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      <ErrorMessage error={withdraw.error ?? link.error ?? pass.error} />
      {collects && contacts.length > 0 && !asking && (
        <div className="flex flex-wrap gap-2">
          <Button variant={toAsk ? 'primary' : 'secondary'} onClick={start}>{t('crm.ask')}</Button>
          {visit && toAsk && <Button disabled={pass.isPending} onClick={() => pass.mutate(undefined)}>{t('crm.pass')}</Button>}
          {contacts.some((c) => c.value.includes('@')) && <Button disabled={link.isPending} onClick={() => { setMessage(''); link.mutate(undefined) }}>{t('crm.sendLink')}</Button>}
          <Button disabled={withdraw.isPending} onClick={() => { if (window.confirm(t('crm.confirmWithdrawAll'))) { setMessage(''); withdraw.mutate(null) } }}>{t('crm.withdrawAll')}</Button>
        </div>
      )}
      {asking && <Collect customerId={customerId} onClose={(done) => { setAsking(false); if (done) setMessage(t('crm.recorded')) }} />}
    </section>
  )
}

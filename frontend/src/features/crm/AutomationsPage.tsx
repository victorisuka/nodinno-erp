import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { TONES, TRIGGERS, type Automation } from './campaigns'
import { moment } from './model'
import { CrmPage } from './shared'

/** Messages automatiques : un par déclencheur, avec ses versions (7.5). */
export function AutomationsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const list = useHereQuery<Automation[]>('crm/automations')
  const manages = canHere('campaign_template.manage')
  return (
    <CrmPage title={t('menu.crm.automations')} subtitle={t('automations.help')} loading={list.isPending && !!establishmentId} error={list.error}>
      {list.data && TRIGGERS.map((trigger) => {
        const rows = list.data.filter((row) => row.trigger === trigger)
        const next = rows.some((row) => row.status === 'brouillon' || row.status === 'programmee')
        return (
          <section key={trigger} className="space-y-3">
            <CardTitle action={manages && rows.length === 0 && <LinkButton to={`/messages-automatiques/nouveau?pour=${trigger}`}>{t('automations.prepare')}</LinkButton>}>{t(`automations.triggers.${trigger}`)}</CardTitle>
            <p className="text-sm text-neutral-600">{t(`automations.when.${trigger}`)}</p>
            {rows.length === 0 && <p>{t('automations.off')}</p>}
            <ul className="divide-y">
              {rows.map((row) => (
                <li key={row.id} className="space-y-1 py-2">
                  <p className="flex flex-wrap items-center gap-2">
                    <Link className="font-medium underline" to={`/messages-automatiques/${row.id}`}>{row.name}</Link>
                    <Badge tone={row.status === 'en_cours' ? 'good' : TONES[row.status]}>{t(`automations.statuses.${row.status}`)}</Badge>
                  </p>
                  <p className="text-sm text-neutral-600">
                    {[t('automations.version', { number: row.number }), t(`preferences.channels.${row.channel}`), row.scheduled_at && t('automations.since', { date: moment(row.scheduled_at) }),
                      row.launched_at && t('campaigns.reached', { count: row.reached })].filter(Boolean).join(' · ')}
                  </p>
                  {row.note && <p className="text-sm text-amber-800">{t(`automations.notes.${row.note}`)}</p>}
                </li>
              ))}
            </ul>
            {rows.length > 0 && !next && manages && <p className="text-sm text-neutral-600">{t('automations.changeHelp')}</p>}
          </section>
        )
      })}
    </CrmPage>
  )
}

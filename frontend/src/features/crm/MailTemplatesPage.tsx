import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import type { TemplateRow } from './campaigns'
import { dayOf } from './model'
import { CrmPage } from './shared'

/** Modèles de messages, communs à toute l'organisation (E244). */
export function MailTemplatesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<TemplateRow[]>('crm/mail-templates')
  return (
    <CrmPage title={t('menu.crm.templates')} subtitle={t('campaigns.templatesHelp')} loading={list.isPending && !!establishmentId} error={list.error}
      actions={<LinkButton variant="primary" to="/modeles-messages/nouveau">{t('campaigns.newTemplate')}</LinkButton>}>
      <section>
        {list.data?.length === 0 && <p>{t('campaigns.noTemplateYet')}</p>}
        <ul className="divide-y">
          {list.data?.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
              <span>
                <Link className="font-medium underline" to={`/modeles-messages/${row.id}`}>{row.name}</Link>
                <span className="block text-sm text-neutral-600">{t(`preferences.purposes.${row.purpose}`)} · {t(`preferences.channels.${row.channel}`)}</span>
              </span>
              {row.number && row.published_at
                ? <Badge tone="good">{t('campaigns.versionOf', { number: row.number, date: dayOf(row.published_at) })}</Badge>
                : <Badge>{t('campaigns.neverPublished')}</Badge>}
            </li>
          ))}
        </ul>
      </section>
    </CrmPage>
  )
}

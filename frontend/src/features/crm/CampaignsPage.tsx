import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { STATUSES, TONES, type CampaignRow } from './campaigns'
import { moment, type Page } from './model'
import { CrmPage, Pager } from './shared'

/** Campagnes : ce qui se prépare, ce qui part, ce qui est parti (E241). */
export function CampaignsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<CampaignRow>>(`crm/campaigns?${new URLSearchParams({ page: String(page), ...(status && { status }) })}`)
  return (
    <CrmPage title={t('menu.crm.campaigns')} subtitle={t('campaigns.help')} loading={list.isPending && !!establishmentId} error={list.error}
      actions={canHere('campaign.create') && <LinkButton variant="primary" to="/campagnes/nouvelle">{t('campaigns.new')}</LinkButton>}>
      <section className="space-y-4">
        <Select label={t('campaigns.show')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          {STATUSES.map((s) => <option key={s} value={s}>{t(`campaigns.statuses.${s}`)}</option>)}
        </Select>
        {list.data?.results.length === 0 && <p>{t('campaigns.none')}</p>}
        <ul className="divide-y">
          {list.data?.results.map((row) => (
            <li key={row.id} className="space-y-1 py-3">
              <p className="flex flex-wrap items-center gap-2">
                <Link className="font-medium underline" to={`/campagnes/${row.id}`}>{row.name}</Link>
                <Badge tone={TONES[row.status]}>{t(`campaigns.statuses.${row.status}`)}</Badge>
              </p>
              <p className="text-sm text-neutral-600">
                {[t(`preferences.purposes.${row.purpose}`), t(`preferences.channels.${row.channel}`), row.segment, row.scheduled_at && moment(row.scheduled_at),
                  row.launched_at && t('campaigns.reached', { count: row.reached }), row.waiting > 0 && t('campaigns.waiting', { count: row.waiting })].filter(Boolean).join(' · ')}
              </p>
              {row.note && <p className="text-sm text-amber-800">{t(`campaigns.notes.${row.note}`)}</p>}
            </li>
          ))}
        </ul>
        {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
      </section>
    </CrmPage>
  )
}

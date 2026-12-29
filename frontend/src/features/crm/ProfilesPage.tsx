import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import type { Page } from './model'
import type { SegmentRow } from './segments'
import { CrmPage, Pager } from './shared'

type Row = components['schemas']['ProfileRow']
const ORDERS = ['recent', 'stays', 'nights', 'name'] as const

/** Clients déjà venus, avec leurs mesures (E234). */
export function ProfilesPage() {
  const { t } = useTranslation()
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ page: String(page), ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) })
  const { canHere } = useOrganisation()
  const segments = useHereQuery<Page<SegmentRow>>('crm/segments?status=actif&page_size=100', canHere('segment.view'))
  const list = useHereQuery<Page<Row>>(`crm/profiles?${query}`)
  const set = (name: string, value: string) => { setFilters({ ...filters, [name]: value }); setPage(1) }
  return (
    <CrmPage title={t('menu.crm.profiles')} subtitle={t('profiles.listHelp')}>
      <div className="form-grid">
        <Field label={t('profiles.search')} type="search" maxLength={100} value={filters.search ?? ''} onChange={(e) => set('search', e.target.value)} />
        <Select label={t('profiles.kind')} value={filters.kind ?? ''} onChange={(e) => set('kind', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {['personne', 'societe'].map((k) => <option key={k} value={k}>{t(`profiles.kinds.${k}`)}</option>)}
        </Select>
        <Field label={t('profiles.absentSince')} type="date" value={filters.absent_since ?? ''} onChange={(e) => set('absent_since', e.target.value)} />
        {!!segments.data?.results.length && (
          <Select label={t('segments.filter')} value={filters.segment ?? ''} onChange={(e) => set('segment', e.target.value)}>
            <option value="">{t('common.all')}</option>
            {segments.data.results.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
        )}
        <Select label={t('profiles.order')} value={filters.order ?? 'recent'} onChange={(e) => set('order', e.target.value)}>
          {ORDERS.map((o) => <option key={o} value={o}>{t(`profiles.orders.${o}`)}</option>)}
        </Select>
      </div>
      <label className="flex gap-2">
        <input type="checkbox" checked={filters.returning === 'true'} onChange={(e) => set('returning', e.target.checked ? 'true' : '')} /> {t('profiles.onlyReturning')}
      </label>
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('profiles.none')}</p>}
      {!!list.data?.results.length && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="pb-2 text-left">{t('profiles.count', { count: list.data.count })}</caption>
            <thead>
              <tr className="text-left">
                <th scope="col">{t('profiles.customer')}</th><th scope="col">{t('profiles.lastVisit')}</th>
                {(['stays', 'nights', 'visits', 'events'] as const).map((m) => <th key={m} scope="col" className="text-right">{t(`profiles.columns.${m}`)}</th>)}
              </tr>
            </thead>
            <tbody>
              {list.data.results.map((row) => (
                <tr key={row.customer_id} className="border-t">
                  <th scope="row" className="py-2 font-normal">
                    <Link className="font-medium underline" to={`/historique-clients/${row.customer_id}`}>{row.name}</Link>{' '}
                    {row.returning && <Badge tone="good">{t('profiles.returning')}</Badge>}
                    <span className="block text-xs text-neutral-600">{[row.number, row.company].filter(Boolean).join(' · ')}</span>
                  </th>
                  <td>{row.last_visit_on ? showDates(row.last_visit_on) : t('profiles.never')}</td>
                  {[row.stays, row.nights, row.visits, row.events].map((n, i) => <td key={i} className="text-right tabular-nums">{n}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </CrmPage>
  )
}

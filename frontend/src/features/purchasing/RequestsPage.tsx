import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { REQUEST_STATUSES, REQUEST_TONES, type RequestPage } from './model'

/** E134 : demandes des services, par état (Achats, section 4). */
export function RequestsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  // Les filtres restent dans l'adresse : on les retrouve au retour d'une fiche.
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const list = useHereQuery<RequestPage>(`purchasing/requests?${params}`)
  const title = t('menu.purchasing.requests')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  const filtered = [...params.keys()].some((name) => name !== 'page')
  return (
    <AdminPage title={title} loading={list.isPending} error={list.error}
      actions={(
        <>
          {canHere('purchase_order.create') && <LinkButton to="/demandes-a-commander">{t('purchasing.requests.toOrder')}</LinkButton>}
          {canHere('purchase_request.create') && <LinkButton variant="primary" to="/demandes-achat/nouvelle">{t('purchasing.requests.new')}</LinkButton>}
        </>
      )}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('purchasing.requests.search')} value={params.get('q') ?? ''} onChange={(e) => filter('q', e.target.value)} />
        <Select label={t('purchasing.requests.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('purchasing.requests.allStatuses')}</option>
          {REQUEST_STATUSES.map((s) => <option key={s} value={s}>{t(`purchasing.requests.statuses.${s}`)}</option>)}
        </Select>
      </div>
      <label className="flex gap-2"><input type="checkbox" checked={params.has('mine')} onChange={(e) => filter('mine', e.target.checked ? '1' : '')} /> {t('purchasing.requests.onlyMine')}</label>
      {list.data?.results.length === 0 && <p>{t(filtered ? 'purchasing.requests.noMatch' : 'purchasing.requests.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-1">
            <p className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/demandes-achat/${row.id}`}>{row.number || t('purchasing.requests.draftOf', { date: showDates(row.created_at.slice(0, 10)) })}</Link>
              <Badge tone={REQUEST_TONES[row.status]}>{t(`purchasing.requests.statuses.${row.status}`)}</Badge>
              {row.urgent && <Badge tone="critical">{t('purchasing.requests.urgent')}</Badge>}
            </p>
            <p className="text-sm text-neutral-600">{[row.department, row.requested_by, row.needed_on && t('purchasing.requests.neededFor', { date: showDates(row.needed_on) })].filter(Boolean).join(' · ')}</p>
            <p className="text-sm">{row.lines.slice(0, 5).join(', ')}{row.lines.length > 5 && ` ${t('purchasing.requests.more', { count: row.lines.length - 5 })}`}</p>
          </li>
        ))}
      </ul>
      {(page > 1 || list.data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => filter('page', String(page - 1))}>{t('common.previous')}</Button>
          <Button disabled={!list.data?.next} onClick={() => filter('page', String(page + 1))}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { COUNT_TONES, useWarehouses, type CountSheet } from './model'

type Row = components['schemas']['CountRow']
type Page = { count: number; next: string | null; results: Row[] }

/** Inventaires : ceux en cours, et l'historique (EF-INV-06). */
export function CountsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [page, setPage] = useState(1)
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Page>(`inventory/counts?page=${page}`)
  const title = t('menu.inventory.counts')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={t('inventory.counts.help')} loading={list.isPending} error={list.error}
      actions={canHere('stock_movement.create') && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('inventory.counts.new')}</Button>}>
      {adding && <NewCount onCancel={() => setAdding(false)} />}
      {list.data?.results.length === 0 && <p>{t('inventory.counts.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((c) => (
          <li key={c.id} className="space-y-1">
            <p className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/inventaires/${c.id}`}>{t('inventory.counts.title', { number: c.number })}</Link>
              <span>{c.warehouse_name}</span>
              <Badge tone={COUNT_TONES[c.status!]}>{t(`inventory.counts.statuses.${c.status}`)}</Badge>
            </p>
            <p className="text-sm text-neutral-600">
              {t('inventory.counts.opened', { date: new Date(c.opened_at).toLocaleString('fr-FR'), name: c.opened_by ?? '—' })}
              {c.closed_at && ` · ${t('inventory.counts.closed', { date: new Date(c.closed_at).toLocaleString('fr-FR'), name: c.closed_by ?? '—' })}`}
            </p>
          </li>
        ))}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

function NewCount({ onCancel }: { onCancel: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const warehouses = useWarehouses()
  const [chosen, setChosen] = useState('')
  const place = chosen || (warehouses.data?.find((w) => w.is_default)?.id ?? '')
  const open = useOrgMutation<CountSheet>(() => ({ path: 'inventory/counts', here: true, body: { warehouse_id: place } }), (c) => navigate(`/inventaires/${c.id}`))
  return (
    <section className="space-y-3">
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{t('inventory.counts.new')}</CardTitle>
      <Select label={t('inventory.warehouse')} value={place} onChange={(e) => setChosen(e.target.value)}>
        {warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
      </Select>
      <p className="text-sm text-neutral-600">{t('inventory.counts.lockHelp')}</p>
      <ErrorMessage error={warehouses.error ?? open.error} />
      <Button variant="primary" disabled={!place || open.isPending} onClick={() => open.mutate(undefined)}>{t('inventory.counts.start')}</Button>
    </section>
  )
}

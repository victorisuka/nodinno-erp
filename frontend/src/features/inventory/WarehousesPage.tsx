import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { useWarehouses, type Warehouse } from './model'
import { ArchivedToggle, RowActions } from './shared'

/** Dépôts de l'établissement (EF-INV-02). */
export function WarehousesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useWarehouses(archived)
  const title = t('menu.inventory.warehouses')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={t('inventory.warehousesHelp')} loading={list.isPending} error={list.error}
      actions={!adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('inventory.newWarehouse')}</Button>}>
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>}>{t('inventory.newWarehouse')}</CardTitle>
          <WarehouseForm onDone={() => setAdding(false)} />
        </section>
      )}
      <ArchivedToggle checked={archived} onChange={setArchived} />
      {list.data?.length === 0 && <p>{t('inventory.noWarehouse')}</p>}
      <ul className="divide-y">
        {list.data?.map((w) => (
          <li key={w.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{w.name}</strong>
                  {w.is_default && <Badge tone="info">{t('inventory.default')}</Badge>}
                  {w.status === 'archive' && <Badge>{t('inventory.archived')}</Badge>}
                </p>
                {w.location && <p className="text-sm text-neutral-600">{w.location}</p>}
              </div>
              <RowActions path="warehouses" row={w} onEdit={() => setEditing(editing === w.id ? null : w.id)} />
            </div>
            {editing === w.id && <WarehouseForm key={w.version} warehouse={w} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

function WarehouseForm({ warehouse, onDone }: { warehouse?: Warehouse; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<Warehouse, Record<string, string>>((v) => ({
    path: warehouse ? `inventory/warehouses/${warehouse.id}` : 'inventory/warehouses',
    method: warehouse ? 'PATCH' : 'POST',
    here: true,
    body: { name: v.name, location: v.location, ...(warehouse ? { version: warehouse.version, is_default: v.is_default === 'on' } : {}) },
  }), onDone)
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(warehouse ? 'profile.save' : 'inventory.create')}>
      <Field name="name" label={t('inventory.name')} defaultValue={warehouse?.name} placeholder={t('inventory.warehouseExample')} maxLength={60} required />
      <Field name="location" label={t('inventory.location')} defaultValue={warehouse?.location} maxLength={100} />
      {warehouse && !warehouse.is_default && <label className="flex gap-2 text-sm"><input type="checkbox" name="is_default" /> {t('inventory.makeDefault')}</label>}
    </Form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { plain } from '@/features/shell/nav'
import type { Item } from './model'
import { Blockers } from './shared'

type Change = { item: Item; sold_out: boolean; remaining_quantity?: number | null }

/** E103 Articles épuisés : un geste depuis la salle ou la cuisine (3.2). */
export function AvailabilityPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [search, setSearch] = useState('')
  const [lasting, setLasting] = useState(false)
  const list = useHereQuery<Item[]>('pos/menu-items')
  const save = useOrgMutation<Item, Change>(({ item, ...body }) => ({
    path: `pos/menu-items/${item.id}/availability`, here: true, body: { ...body, until_further_notice: lasting },
  }))
  if (!establishmentId) return <AdminPage title={t('menu.pos.availability')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const rows = (list.data ?? []).filter((item) => plain(item.name).includes(plain(search)))
  // Ce qui manque d'abord : c'est ce que la salle vient vérifier.
  rows.sort((a, b) => Number(b.sold_out) - Number(a.sold_out))
  return (
    <AdminPage title={t('menu.pos.availability')} subtitle={t('pos.availabilityHelp')} loading={list.isPending} error={list.error}>
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <Field type="search" label={t('pos.searchItem')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="flex gap-2 pb-2"><input type="checkbox" checked={lasting} onChange={(e) => setLasting(e.target.checked)} /> {t('pos.lasting')}</label>
      </div>
      <ErrorMessage error={save.error} />
      {rows.length === 0 && <p>{t('pos.noItem')}</p>}
      <ul className="divide-y">
        {rows.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-3">
            <p className="flex flex-wrap items-center gap-2"><strong>{item.name}</strong> <Blockers item={item} /></p>
            <div className="flex flex-wrap items-center gap-2">
              <Quantity key={String(item.remaining_quantity)} item={item} pending={save.isPending}
                onSave={(remaining_quantity) => save.mutate({ item, sold_out: false, remaining_quantity })} />
              <Button className="min-h-11" variant={item.sold_out ? 'secondary' : 'primary'} disabled={save.isPending}
                aria-label={t(item.sold_out ? 'pos.backOnSaleNamed' : 'pos.markSoldOutNamed', { name: item.name })}
                onClick={() => save.mutate({ item, sold_out: !item.sold_out })}>
                {t(item.sold_out ? 'pos.backOnSale' : 'pos.markSoldOut')}
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

function Quantity({ item, pending, onSave }: { item: Item; pending: boolean; onSave: (value: number | null) => void }) {
  const { t } = useTranslation()
  const [value, setValue] = useState(item.remaining_quantity === null ? '' : String(item.remaining_quantity))
  return (
    <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); onSave(value === '' ? null : Number(value)) }}>
      <input type="number" min="0" max="100000" value={value} onChange={(e) => setValue(e.target.value)}
        aria-label={t('pos.remainingOf', { name: item.name })} placeholder={t('pos.quantity')} className="control min-h-11 w-28" />
      <Button type="submit" variant="secondary" className="min-h-11" disabled={pending}>{t('pos.setQuantity')}</Button>
    </form>
  )
}

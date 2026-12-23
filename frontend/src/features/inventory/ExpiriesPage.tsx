import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Field, Form, LinkButton } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { plain as fold } from '@/features/shell/nav'
import { amount } from '@/features/socle/billing'
import { EXPIRY_TONES, NUMBER, decimal, plain, quantity, useBatches, type Batch, type BatchList } from './model'

const URGENT = ['perime', 'proche', 'sans_date'] as const
const STATES = [...URGENT, 'bon'] as const

/** Péremptions : ce qui est à jeter, à utiliser vite, ou encore à dater (EF-INV-07). */
export function ExpiriesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [search, setSearch] = useState('')
  const [all, setAll] = useState(false)
  const batches = useBatches()
  const title = t('menu.inventory.expiries')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const rows = batches.data?.rows ?? []
  const found = rows.filter((b) => fold(`${b.item_name} ${b.lot} ${b.warehouse_name}`).includes(fold(search)))
  const states = (all ? STATES : URGENT).filter((state) => found.some((b) => b.state === state))
  return (
    <AdminPage title={title} loading={batches.isPending} error={batches.error} subtitle={t('inventory.expiry.help')}>
      {rows.length === 0 ? <p>{t('inventory.expiry.none')}</p> : (
        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <Field type="search" label={t('inventory.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
          <label className="flex gap-2 pb-2"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> {t('inventory.expiry.showGood')}</label>
        </div>
      )}
      {rows.length > 0 && states.length === 0 && <p>{t(search ? 'inventory.noMatch' : 'inventory.expiry.nothingUrgent')}</p>}
      {states.map((state) => (
        <section key={state} aria-label={t(`inventory.expiry.sections.${state}`)}>
          <h2 className="font-semibold">{t(`inventory.expiry.sections.${state}`)}</h2>
          <ul className="divide-y">
            {found.filter((b) => b.state === state).map((b) => (
              <Row key={b.id ?? `${b.item_id}-${b.warehouse_id}`} batch={b} currency={batches.data!.currency} editable={canHere('stock_movement.create')} />
            ))}
          </ul>
        </section>
      ))}
    </AdminPage>
  )
}

function Row({ batch, currency, editable }: { batch: Batch; currency: string; editable: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const loss = new URLSearchParams({ nouveau: 'perte', article: batch.item_id, depot: batch.warehouse_id, lot: batch.id ?? '', quantite: plain(batch.quantity) })
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="flex flex-wrap items-center gap-2">
            <strong>{batch.item_name}</strong>
            <span className="tabular-nums">{quantity(batch.quantity, t(`inventory.units.${batch.unit}`))}</span>
            <Badge tone={EXPIRY_TONES[batch.state]}>{batch.expires_on ? t(batch.state === 'perime' ? 'inventory.expiry.past' : 'inventory.expiry.on', { date: batch.expires_on }) : t('inventory.expiry.undated')}</Badge>
          </p>
          <p className="text-sm text-neutral-600">
            {[batch.warehouse_name, batch.lot && t('inventory.expiry.lotNamed', { lot: batch.lot }), batch.value !== null && amount(batch.value, currency)].filter(Boolean).join(' · ')}
          </p>
        </div>
        {editable && !open && (
          <div className="flex flex-wrap gap-2">
            {batch.state === 'perime' && <LinkButton to={`/mouvements-stock?${loss}`} aria-label={t('inventory.expiry.discardNamed', { name: batch.item_name })}>{t('inventory.expiry.discard')}</LinkButton>}
            <Button onClick={() => setOpen(true)} aria-label={t(batch.id ? 'inventory.expiry.correctNamed' : 'inventory.expiry.giveNamed', { name: batch.item_name })}>
              {t(batch.id ? 'inventory.expiry.correct' : 'inventory.expiry.give')}
            </Button>
          </div>
        )}
      </div>
      {open && <DateForm batch={batch} onDone={() => setOpen(false)} />}
    </li>
  )
}

/** Corrige la date d'un lot, ou date une partie du stock d'avant le suivi. */
function DateForm({ batch, onDone }: { batch: Batch; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<BatchList, Record<string, string>>((v) => ({
    path: batch.id ? `inventory/batches/${batch.id}` : 'inventory/batches',
    method: batch.id ? 'PATCH' : 'POST',
    here: true,
    body: {
      expires_on: v.expires_on, lot: v.lot,
      ...(batch.id ? { version: batch.version } : { item_id: batch.item_id, warehouse_id: batch.warehouse_id, quantity: decimal(v.quantity) }),
    },
  }), onDone)
  return (
    <div className="space-y-3">
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
        {!batch.id && <Field name="quantity" label={t('inventory.quantityIn', { unit: t(`inventory.units.${batch.unit}`) })} inputMode="decimal" pattern={NUMBER} required defaultValue={plain(batch.quantity)} />}
        <Field name="expires_on" type="date" label={t('inventory.expiry.date')} required defaultValue={batch.expires_on ?? ''} />
        <Field name="lot" label={t('inventory.expiry.lot')} maxLength={40} defaultValue={batch.lot} />
      </Form>
      <Button onClick={onDone}>{t('common.cancel')}</Button>
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { listPath, useSetup, type Item, type Outlet, type Station } from './model'
import { ArchivedToggle, CheckList, RowActions } from './shared'

const KINDS = ['salle', 'terrasse', 'bar', 'comptoir', 'service_en_chambre'] as const

/** E104 Points de vente : lieux, caisses, horaires des services et postes de préparation (3.1). */
export function OutletsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const outlets = useHereQuery<Outlet[]>(listPath('outlets', archived))
  const setup = useSetup()
  if (!establishmentId) return <AdminPage title={t('menu.pos.outlets')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const registerNames = (ids: string[]) => ids.map((id) => setup.data?.registers.find((r) => r.id === id)?.name).filter(Boolean).join(', ')
  return (
    <AdminPage title={t('menu.pos.outlets')} subtitle={t('pos.outletsHelp')} loading={outlets.isPending || setup.isPending}
      error={outlets.error ?? setup.error}
      actions={outlets.data && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('pos.newOutlet')}</Button>}>
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('pos.cancel')}</Button>}>{t('pos.newOutlet')}</CardTitle>
          <OutletForm onDone={() => setAdding(false)} />
        </section>
      )}
      <ArchivedToggle checked={archived} onChange={setArchived} />
      {outlets.data?.length === 0 && <p>{t('pos.noOutlet')}</p>}
      <ul className="divide-y">
        {outlets.data?.map((o) => (
          <li key={o.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{o.name}</strong> <span className="text-neutral-600">{o.code} · {t(`pos.kinds.${o.kind}`)}</span>
                  {o.status === 'archive' && <Badge>{t('pos.archived')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {o.register_ids.length ? t('pos.registersOf', { names: registerNames(o.register_ids) }) : t('pos.noRegister')}
                  {o.services.length > 0 && ` · ${o.services.map((s) => `${s.name} ${s.start}–${s.end}`).join(', ')}`}
                </p>
              </div>
              <RowActions path="outlets" row={o} onEdit={() => setEditing(editing === o.id ? null : o.id)}>
                {o.status === 'actif' && <LinkButton to={`/points-de-vente/${o.id}/plan`} aria-label={t('pos.plan.title', { name: o.name })}>{t('pos.plan.link')}</LinkButton>}
              </RowActions>
            </div>
            {editing === o.id && <OutletForm key={o.version} outlet={o} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
      <Stations />
    </AdminPage>
  )
}

function OutletForm({ outlet, onDone }: { outlet?: Outlet; onDone: () => void }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const [services, setServices] = useState(outlet?.services ?? [])
  const [registers, setRegisters] = useState<string[]>(outlet?.register_ids ?? [])
  const [payFirst, setPayFirst] = useState(outlet?.pay_first ?? false)
  const { canHere } = useOrganisation()
  const items = useHereQuery<Item[]>('pos/menu-items', !!outlet && canHere('menu_item.view'))
  // Un supplément s'ajoute tout seul : ni choix à faire, ni prix à saisir.
  const trays = items.data?.filter((i) => !i.is_menu && !i.open_price && !i.group_ids.length) ?? []
  const save = useOrgMutation<Outlet, Record<string, string>>((v) => ({
    path: outlet ? `pos/outlets/${outlet.id}` : 'pos/outlets',
    method: outlet ? 'PATCH' : 'POST',
    here: true,
    body: {
      ...(outlet ? { version: outlet.version } : { code: v.code }),
      name: v.name, kind: v.kind, services, register_ids: registers, pay_first: payFirst,
      ...(outlet ? { reservation_notice: Number(v.reservation_notice), ...(items.data ? { tray_item_id: v.tray_item_id || null } : {}) } : {}),
    },
  }), onDone)
  const change = (index: number, field: 'name' | 'start' | 'end', value: string) =>
    setServices(services.map((s, i) => (i === index ? { ...s, [field]: value } : s)))
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(outlet ? 'profile.save' : 'pos.create')}>
      {!outlet && <Field name="code" label={t('pos.code')} placeholder="REST" maxLength={20} pattern="[A-Za-z0-9_\-]+" required />}
      <Field name="name" label={t('pos.name')} defaultValue={outlet?.name} maxLength={100} required />
      <Select name="kind" label={t('pos.kind')} defaultValue={outlet?.kind}>
        {KINDS.map((kind) => <option key={kind} value={kind}>{t(`pos.kinds.${kind}`)}</option>)}
      </Select>
      {setup.data?.registers.length
        ? <CheckList legend={t('pos.registers')} options={setup.data.registers} value={registers} onChange={setRegisters} />
        : <p className="text-sm text-neutral-600">{t('pos.createRegister')}</p>}
      <label className="flex gap-2 text-sm">
        <input type="checkbox" checked={payFirst} onChange={(e) => setPayFirst(e.target.checked)} /> {t('pos.payFirst')}
      </label>
      {outlet && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field name="reservation_notice" label={t('pos.reservations.notice')} type="number" min="0" max="720" required defaultValue={outlet.reservation_notice} />
          {items.data && (
            <Select name="tray_item_id" label={t('pos.scheduled.tray')} defaultValue={outlet.tray_item_id ?? ''}>
              <option value="">{t('pos.scheduled.noTray')}</option>
              {trays.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
            </Select>
          )}
        </div>
      )}
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-neutral-700">{t('pos.services')}</legend>
        <p className="text-sm text-neutral-600">{t('pos.servicesHelp')}</p>
        {services.map((s, i) => (
          <div key={i} className="flex flex-wrap items-end gap-3">
            <Field label={t('pos.serviceName')} value={s.name} maxLength={40} required onChange={(e) => change(i, 'name', e.target.value)} />
            <Field label={t('pos.from')} type="time" value={s.start} required onChange={(e) => change(i, 'start', e.target.value)} />
            <Field label={t('pos.to')} type="time" value={s.end} required onChange={(e) => change(i, 'end', e.target.value)} />
            <Button onClick={() => setServices(services.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>
          </div>
        ))}
        <Button onClick={() => setServices([...services, { name: '', start: '11:00', end: '15:00' }])}>{t('pos.addService')}</Button>
      </fieldset>
    </Form>
  )
}

function Stations() {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useHereQuery<Station[]>(listPath('stations', archived))
  return (
    <section className="space-y-4">
      <CardTitle action={<ArchivedToggle checked={archived} onChange={setArchived} />}>{t('pos.stations')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('pos.stationsHelp')}</p>
      <ul className="divide-y">
        {list.data?.map((s) => (
          <li key={s.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex items-center gap-2">{s.name} {s.status === 'archive' && <Badge>{t('pos.archived')}</Badge>}</p>
              <RowActions path="stations" row={s} onEdit={() => setEditing(editing === s.id ? null : s.id)} />
            </div>
            {editing === s.id && <StationForm key={s.version} station={s} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
      <StationForm key={`new-${list.data?.length}`} />
    </section>
  )
}

function StationForm({ station, onDone }: { station?: Station; onDone?: () => void }) {
  const { t } = useTranslation()
  const places = useSetup().data?.stock_places ?? []
  const save = useOrgMutation<Station, Record<string, string>>((v) => ({
    path: station ? `pos/stations/${station.id}` : 'pos/stations',
    method: station ? 'PATCH' : 'POST',
    here: true,
    body: { name: v.name, ...(station ? { version: station.version, ...(places.length ? { warehouse_id: v.warehouse_id || null } : {}) } : {}) },
  }), onDone)
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(station ? 'profile.save' : 'pos.addStation')}>
      <Field name="name" label={t(station ? 'pos.name' : 'pos.newStation')} defaultValue={station?.name} maxLength={60} required />
      {station && places.length > 0 && (
        <Select name="warehouse_id" label={t('pos.recipes.stationPlace')} defaultValue={station.warehouse_id ?? ''}>
          <option value="">{t('pos.recipes.defaultPlace')}</option>
          {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      )}
    </Form>
  )
}

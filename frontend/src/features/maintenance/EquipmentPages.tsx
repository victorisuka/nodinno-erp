import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton, Loading } from '@/components/ui'
import { QrCode } from '@/features/account/QrCode'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { imageUrl } from '@/features/socle/billing'
import { NUMBER, decimal } from '@/features/inventory/model'
import { showDates } from '@/lib/dates'
import { CRITICALITIES, EQUIPMENT_STATUSES, EQUIPMENT_TONES, moment, type Equipment, type EquipmentOptions, type EquipmentPage as EquipmentList, type History, type Place } from './model'
import { Places } from './Places'
import { ChoiceField, FileButton, Pager, Picture } from './shared'

/** E185 : équipements, arbre des lieux et étiquettes. */
export function EquipmentPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('view') === 'lieux' ? 'lieux' : 'equipements'
  const title = t('menu.maintenance.equipment')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title}
      actions={tab === 'equipements' && (
        <>
          <LinkButton to={`/equipements/etiquettes?${params}`}>{t('maintenance.labels')}</LinkButton>
          {canHere('equipment.edit') && <LinkButton variant="primary" to="/equipements/nouveau">{t('maintenance.newEquipment')}</LinkButton>}
        </>
      )}>
      <div role="tablist" className="tabs">
        {(['equipements', 'lieux'] as const).map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={tab === name} onClick={() => setParams(name === 'lieux' ? { view: 'lieux' } : {}, { replace: true })}>{t(`maintenance.tabs.${name}`)}</button>)}
      </div>
      {tab === 'lieux' ? <Places /> : <List />}
    </AdminPage>
  )
}

function List() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const list = useHereQuery<EquipmentList>(`maintenance/equipment?${params}`)
  const places = useHereQuery<Place[]>('maintenance/locations')
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  if (list.isPending) return <Loading />
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field type="search" label={t('maintenance.searchEquipment')} value={params.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
        <Select label={t('maintenance.place')} value={params.get('location') ?? ''} onChange={(e) => filter('location', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {places.data?.map((p) => <option key={p.id} value={p.id}>{p.path}</option>)}
        </Select>
        <Select label={t('maintenance.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {EQUIPMENT_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.equipmentStatuses.${s}`)}</option>)}
        </Select>
      </div>
      <ErrorMessage error={list.error ?? places.error} />
      {list.data?.results.length === 0 && <p>{t('maintenance.noEquipmentFound')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((e) => (
          <li key={e.id} className="space-y-1">
            <p className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/equipements/${e.id}`}>{e.name}</Link>
              <span className="text-sm tabular-nums text-neutral-600">{e.code}</span>
              <Badge tone={EQUIPMENT_TONES[e.status]}>{t(`maintenance.equipmentStatuses.${e.status}`)}</Badge>
              {e.criticality === 'vitale' && <Badge tone="warning">{t('maintenance.criticalities.vitale')}</Badge>}
              {e.under_warranty && <Badge tone="info">{t('maintenance.underWarranty')}</Badge>}
            </p>
            <p className="text-sm text-neutral-600">{e.location} · {e.family}</p>
          </li>
        ))}
      </ul>
      <Pager page={page} next={list.data?.next} onPage={(p) => filter('page', String(p))} />
    </>
  )
}

/** L'étiquette ouvre cette adresse : la fiche, ou le signalement pour qui ne la voit pas. */
export function ScannedEquipmentPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [params] = useSearchParams()
  const code = (params.get('code') ?? '').toUpperCase()
  const allowed = canHere('equipment.view')
  const found = useHereQuery<EquipmentList>(`maintenance/equipment?${new URLSearchParams({ search: code })}`, allowed && !!code)
  if (!allowed && canHere('maintenance_request.create')) return <Navigate replace to={`/signaler-une-panne?code=${encodeURIComponent(code)}`} />
  const row = found.data?.results.find((e) => e.code === code)
  if (row) return <Navigate replace to={`/equipements/${row.id}`} />
  return <AdminPage title={t('menu.maintenance.equipment')} back="/equipements" loading={found.isLoading} error={found.error}><p role="alert">{t('maintenance.unknownCode', { code })}</p></AdminPage>
}

export function NewEquipmentPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId } = useOrganisation()
  const save = useOrgMutation<Equipment, Record<string, unknown>>((body) => ({ path: 'maintenance/equipment', here: true, body }), (row) => navigate(`/equipements/${row.id}`))
  const title = t('maintenance.newEquipment')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage title={title} back="/equipements"><EquipmentForm pending={save.isPending} error={save.error} onSubmit={save.mutate} /></AdminPage>
}

const TEXTS = ['brand', 'model', 'serial_number', 'warranty_scope', 'warranty_contact', 'note'] as const
const DATES = ['purchased_on', 'in_service_on', 'warranty_from', 'warranty_until'] as const

function EquipmentForm({ row, pending, error, onSubmit, onCancel }: { row?: Equipment; pending: boolean; error: unknown; onSubmit: (body: Record<string, unknown>) => void; onCancel?: () => void }) {
  const { t } = useTranslation()
  const options = useHereQuery<EquipmentOptions>('maintenance/equipment/options')
  const [place, setPlace] = useState('')
  const [parent, setParent] = useState('')
  const [supplier, setSupplier] = useState(row?.supplier_id ?? '')
  if (!options.data) return options.error ? <ErrorMessage error={options.error} /> : <Loading />
  const { families, locations, equipment, suppliers, assets } = options.data
  // Une famille archivée, un fournisseur ou un bien disparus restent proposés sur leur fiche.
  const keep = <T extends { id: string }>(rows: T[], current: T | null) => (current && !rows.some((r) => r.id === current.id) ? [current, ...rows] : rows)
  return (
    <Form pending={pending || (!row && !place && !parent)} error={error} submit={t(row ? 'maintenance.save' : 'maintenance.create')} onSubmit={(v) => onSubmit({
      ...Object.fromEntries(TEXTS.map((k) => [k, v[k] ?? ''])),
      ...Object.fromEntries(DATES.map((k) => [k, v[k] || null])),
      name: v.name, family_id: v.family_id, criticality: v.criticality, meter_unit: v.meter_unit,
      purchase_value: v.purchase_value ? decimal(v.purchase_value) : null, supplier_id: supplier || null, supplier_name: v.supplier_name ?? '', asset_id: v.asset_id || null,
      ...(row ? { version: row.version } : { code: v.code, location_id: parent ? null : place, parent_id: parent || null }),
    })}>
      <Field name="name" label={t('maintenance.name')} defaultValue={row?.name} maxLength={120} required />
      {!row && <Field name="code" label={t('maintenance.code')} placeholder={t('maintenance.automatic')} maxLength={40} />}
      <Select name="family_id" label={t('maintenance.family')} defaultValue={row?.family_id ?? ''} required>
        <option value="" disabled>{t('maintenance.choose')}</option>
        {keep(families, row ? { id: row.family_id, name: row.family } : null).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
      </Select>
      {!row && !parent && <ChoiceField label={t('maintenance.place')} value={place} onChange={setPlace} choices={locations.map((l) => ({ id: l.id, label: l.path }))} />}
      {!row && equipment.length > 0 && <ChoiceField label={t('maintenance.inside')} value={parent} onChange={setParent} choices={equipment.map((e) => ({ id: e.id, label: `${e.name} (${e.code})` }))} />}
      <Select name="criticality" label={t('maintenance.criticality')} defaultValue={row?.criticality ?? 'ordinaire'}>{CRITICALITIES.map((c) => <option key={c} value={c}>{t(`maintenance.criticalities.${c}`)}</option>)}</Select>
      <Select name="meter_unit" label={t('maintenance.meter')} defaultValue={row?.meter_unit ?? ''}>
        <option value="">{t('maintenance.noMeter')}</option>
        {(['heures', 'cycles'] as const).map((m) => <option key={m} value={m}>{t(`maintenance.meters.${m}`)}</option>)}
      </Select>
      {TEXTS.slice(0, 3).map((k) => <Field key={k} name={k} label={t(`maintenance.fields.${k}`)} defaultValue={row?.[k]} maxLength={k === 'serial_number' ? 100 : 60} />)}
      {DATES.map((k) => <Field key={k} name={k} type="date" label={t(`maintenance.fields.${k}`)} defaultValue={row?.[k] ?? ''} />)}
      <Field name="purchase_value" inputMode="decimal" pattern={NUMBER} label={t('maintenance.fields.purchase_value')} defaultValue={row?.purchase_value ?? ''} />
      <Field name="warranty_scope" label={t('maintenance.fields.warranty_scope')} defaultValue={row?.warranty_scope} maxLength={300} />
      <Field name="warranty_contact" label={t('maintenance.fields.warranty_contact')} defaultValue={row?.warranty_contact} maxLength={200} />
      {(suppliers.length > 0 || row?.supplier_id) && (
        <Select label={t('maintenance.supplier')} value={supplier} onChange={(e) => setSupplier(e.target.value)}>
          <option value="">{t('maintenance.otherSupplier')}</option>
          {keep(suppliers, row?.supplier_id ? { id: row.supplier_id, name: row.supplier_name } : null).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
      )}
      {!supplier && <Field name="supplier_name" label={t('maintenance.supplierName')} defaultValue={row?.supplier_id ? '' : row?.supplier_name} maxLength={150} />}
      {(assets.length > 0 || row?.asset_id) && (
        <Select name="asset_id" label={t('maintenance.asset')} defaultValue={row?.asset_id ?? ''}>
          <option value="">{t('maintenance.noAsset')}</option>
          {keep(assets, row?.asset_id ? { id: row.asset_id, code: row.asset_code, label: '' } : null).map((a) => <option key={a.id} value={a.id}>{[a.code, a.label].filter(Boolean).join(' · ')}</option>)}
        </Select>
      )}
      <Field name="note" label={t('maintenance.note')} defaultValue={row?.note} maxLength={500} />
      {onCancel && <Button onClick={onCancel}>{t('common.cancel')}</Button>}
    </Form>
  )
}

export function EquipmentCardPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Equipment>(`maintenance/equipment/${id}`)
  return (
    <AdminPage title={found.data?.name ?? t('menu.maintenance.equipment')} subtitle={found.data?.code} back="/equipements" loading={found.isPending} error={found.error}>
      {found.data && <Card row={found.data} />}
    </AdminPage>
  )
}

type Panel = '' | 'edit' | 'move' | 'status' | 'reading'

function Card({ row }: { row: Equipment }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [panel, setPanel] = useState<Panel>('')
  const [failure, setFailure] = useState<unknown>(null)
  const history = useHereQuery<History[]>(`maintenance/equipment/${row.id}/history`)
  const act = useOrgMutation<Equipment, { action: string; method?: string; body: Record<string, unknown> }>(({ action, method, body }) => ({ path: `maintenance/equipment/${row.id}${action}`, method, here: true, body }), () => setPanel(''))
  const drop = useOrgMutation(() => ({ path: `maintenance/equipment/${row.id}`, method: 'DELETE', here: true }), () => navigate('/equipements'))
  const edit = canHere('equipment.edit')
  const out = row.status === 'sorti'
  const toggle = (name: Panel) => { act.reset(); setPanel(panel === name ? '' : name) }
  const facts = [
    [t('maintenance.family'), row.family],
    [t('maintenance.fields.brand'), [row.brand, row.model].filter(Boolean).join(' ')],
    [t('maintenance.fields.serial_number'), row.serial_number],
    [t('maintenance.fields.purchased_on'), row.purchased_on && showDates(row.purchased_on)],
    [t('maintenance.fields.purchase_value'), row.purchase_value && Number(row.purchase_value).toLocaleString('fr-FR', { minimumFractionDigits: 2 })],
    [t('maintenance.fields.in_service_on'), row.in_service_on && showDates(row.in_service_on)],
    [t('maintenance.supplier'), row.supplier_name],
    [t('maintenance.asset'), row.asset_code],
    [t('maintenance.meter'), row.meter_unit && `${row.meter_value === null ? '—' : Number(row.meter_value).toLocaleString('fr-FR')} ${t(`maintenance.meters.${row.meter_unit as 'heures' | 'cycles'}`).toLowerCase()}`],
    [t('maintenance.note'), row.note],
  ].filter((f): f is [string, string] => !!f[1])
  return (
    <>
      <section className="flex flex-wrap gap-6">
        <div className="min-w-0 flex-1 space-y-3">
          <p className="flex flex-wrap gap-2">
            <Badge tone={EQUIPMENT_TONES[row.status]}>{t(`maintenance.equipmentStatuses.${row.status}`)}</Badge>
            <Badge tone={row.criticality === 'vitale' ? 'warning' : 'neutral'}>{t(`maintenance.criticalities.${row.criticality}`)}</Badge>
            {row.under_warranty && <Badge tone="info">{t('maintenance.warrantyTo', { date: showDates(row.warranty_until!) })}</Badge>}
          </p>
          <p><strong>{row.location}</strong></p>
          {row.parent && <p>{t('maintenance.insideOf')} <Link className="underline" to={`/equipements/${row.parent.id}`}>{row.parent.name}</Link></p>}
          {row.parts.length > 0 && <p>{t('maintenance.contains')} {row.parts.map((p, i) => <span key={p.id}>{i > 0 && ', '}<Link className="underline" to={`/equipements/${p.id}`}>{p.name}</Link></span>)}</p>}
          {(row.warranty_scope || row.warranty_contact) && <p className="text-sm">{t('maintenance.warranty')} : {[row.warranty_scope, row.warranty_contact].filter(Boolean).join(' · ')}</p>}
          {row.contracts.map((c) => <p key={c.id} className="text-sm">{t('maintenance.contracts.coveredBy')} {[c.name, c.supplier_name, c.contact, c.response_hours !== null && t('maintenance.contracts.response', { count: c.response_hours })].filter(Boolean).join(' · ')}</p>)}
          <div className="flex flex-wrap gap-2">
            {!out && canHere('maintenance_request.create') && <LinkButton variant="primary" to={`/signaler-une-panne?code=${encodeURIComponent(row.code)}`}>{t('maintenance.reportIt')}</LinkButton>}
            {!out && canHere('work_order.create') && <LinkButton to={`/ordres-de-travail/nouveau?equipment=${row.id}`}>{t('maintenance.newOrder')}</LinkButton>}
            {!out && row.meter_unit && canHere('work_order.execute') && <Button onClick={() => toggle('reading')}>{t('maintenance.readMeter')}</Button>}
            {edit && <Button onClick={() => toggle('edit')}>{t('maintenance.edit')}</Button>}
            {edit && !out && <Button onClick={() => toggle('move')}>{t('maintenance.move')}</Button>}
            {edit && <Button onClick={() => toggle('status')}>{t('maintenance.changeStatus')}</Button>}
            {row.has_manual && <Button onClick={() => {
              setFailure(null)
              imageUrl(`maintenance/equipment/${row.id}/manual`, { organisationId, establishmentId }).then((url) => window.open(url, '_blank', 'noopener'), setFailure)
            }}>{t('maintenance.manual')}</Button>}
            {edit && history.data?.length === 0 && row.parts.length === 0 && <Button disabled={drop.isPending} onClick={() => { if (window.confirm(t('maintenance.deleteConfirm', { name: row.name }))) drop.mutate(undefined) }}>{t('maintenance.delete')}</Button>}
          </div>
          <ErrorMessage error={act.error ?? drop.error ?? failure} />
        </div>
        <div className="w-48 space-y-3">
          {row.has_photo && <Picture key={row.version} path={`maintenance/equipment/${row.id}/photo`} alt={t('maintenance.photoOf', { name: row.name })} className="w-48 rounded border border-neutral-200 object-cover" />}
          <div className="w-28 [&_img]:h-auto [&_img]:w-28"><QrCode value={address(row.code)} label={t('maintenance.qrOf', { code: row.code })} /></div>
        </div>
      </section>
      {panel === 'edit' && (
        <>
          <EquipmentForm row={row} pending={act.isPending} error={null} onCancel={() => setPanel('')} onSubmit={(body) => act.mutate({ action: '', method: 'PUT', body })} />
          <section className="grid gap-4 sm:grid-cols-2">
            <FileButton path={`maintenance/equipment/${row.id}/photo`} label={t(row.has_photo ? 'maintenance.changePhoto' : 'maintenance.addPhoto')} />
            <FileButton path={`maintenance/equipment/${row.id}/manual`} accept="application/pdf,image/jpeg,image/png" label={t(row.has_manual ? 'maintenance.changeManual' : 'maintenance.addManual')} />
          </section>
        </>
      )}
      {panel === 'move' && <Move row={row} pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/move', body: { version: row.version, ...body } })} />}
      {panel === 'status' && <Status row={row} pending={act.isPending} onSubmit={(body) => act.mutate({ action: '/status', body: { version: row.version, ...body } })} />}
      {panel === 'reading' && (
        <Form pending={act.isPending} error={null} submit={t('maintenance.saveReading')} onSubmit={(v) => act.mutate({ action: '/readings', body: { value: v.value.replace(',', '.'), replaced: v.replaced === 'on', note: v.note } })}>
          <Field name="value" inputMode="decimal" label={t('maintenance.readingValue')} required />
          <Field name="note" label={t('maintenance.note')} maxLength={200} />
          <label className="flex gap-2"><input type="checkbox" name="replaced" /> {t('maintenance.meterReplaced')}</label>
        </Form>
      )}
      {facts.length > 0 && <dl className="grid gap-4 sm:grid-cols-3">{facts.map(([k, v]) => <div key={k}><dt className="text-sm text-neutral-600">{k}</dt><dd>{v}</dd></div>)}</dl>}
      <section>
        <CardTitle>{t('maintenance.history')}</CardTitle>
        <ErrorMessage error={history.error} />
        {history.data?.length === 0 && <p>{t('maintenance.noHistory')}</p>}
        <ul className="space-y-2">
          {history.data?.map((h, i) => (
            <li key={i} className="text-sm">
              {moment(h.at)} · {t(`maintenance.historyKinds.${h.kind}`)} · {h.id && canHere(h.kind === 'ordre' ? 'work_order.view' : 'maintenance_request.view') ? <Link className="underline" to={`/${h.kind === 'ordre' ? 'ordres-de-travail' : 'demandes-intervention'}/${h.id}`}>{h.label}</Link> : h.label}
              {h.kind === 'ordre' && ` · ${t(`maintenance.orderStatuses.${h.status as 'planifie'}`)}`}{h.kind === 'demande' && ` · ${t(`maintenance.requestStatuses.${h.status as 'nouvelle'}`)}`}{h.detail && ` · ${h.detail}`}
            </li>
          ))}
        </ul>
      </section>
    </>
  )
}

type Submit = { row: Equipment; pending: boolean; onSubmit: (body: Record<string, unknown>) => void }

function Move({ row, pending, onSubmit }: Submit) {
  const { t } = useTranslation()
  const options = useHereQuery<EquipmentOptions>('maintenance/equipment/options')
  const [place, setPlace] = useState('')
  const [parent, setParent] = useState('')
  if (!options.data) return options.error ? <ErrorMessage error={options.error} /> : <Loading />
  return (
    <Form pending={pending || (!place && !parent)} error={null} submit={t('maintenance.move')} onSubmit={() => onSubmit({ location_id: parent ? null : place, parent_id: parent || null })}>
      <p className="text-sm text-neutral-600">{t('maintenance.moveHelp')}</p>
      {!parent && <ChoiceField label={t('maintenance.newPlace')} value={place} onChange={setPlace} choices={options.data.locations.map((l) => ({ id: l.id, label: l.path }))} />}
      <ChoiceField label={t('maintenance.inside')} value={parent} onChange={setParent} choices={options.data.equipment.filter((e) => e.id !== row.id).map((e) => ({ id: e.id, label: `${e.name} (${e.code})` }))} />
    </Form>
  )
}

function Status({ row, pending, onSubmit }: Submit) {
  const { t } = useTranslation()
  const [status, setStatus] = useState<string>(row.status)
  return (
    <Form pending={pending || status === row.status} error={null} submit={t('maintenance.save')} onSubmit={(v) => onSubmit({ status, reason: v.reason ?? '' })}>
      <Select label={t('maintenance.status')} value={status} onChange={(e) => setStatus(e.target.value)}>{EQUIPMENT_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.equipmentStatuses.${s}`)}</option>)}</Select>
      {status === 'sorti' && <Field name="reason" label={t('maintenance.outReason')} maxLength={300} required />}
    </Form>
  )
}

const address = (code: string) => `${window.location.origin}/equipements/scan?code=${encodeURIComponent(code)}`

/** Étiquettes à imprimer. Le code n'ouvre rien sans connexion (16.5). */
export function EquipmentLabelsPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const [page, setPage] = useState(1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  query.set('page_size', '48')
  const found = useHereQuery<EquipmentList>(`maintenance/equipment?${query}`)
  const rows = found.data?.results.filter((e) => e.status !== 'sorti') ?? []
  return (
    <AdminPage title={t('maintenance.labels')} back="/equipements" loading={found.isPending} error={found.error} actions={<Button disabled={rows.length === 0} onClick={() => window.print()}>{t('stay.print')}</Button>}>
      <p className="text-sm text-neutral-600 print:hidden">{t('maintenance.labelsHelp')}</p>
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 print:grid-cols-4">
        {rows.map((e) => (
          <li key={e.id} className="break-inside-avoid space-y-1 rounded border border-neutral-300 p-2 text-center text-xs">
            <div className="mx-auto w-28 [&_img]:h-auto [&_img]:w-28 [&_img]:border-0 [&_img]:p-0"><QrCode value={address(e.code)} label={t('maintenance.qrOf', { code: e.code })} /></div>
            <p className="font-semibold">{e.code}</p>
            <p>{e.name}</p>
          </li>
        ))}
      </ul>
      <Pager page={page} next={found.data?.next} onPage={setPage} />
    </AdminPage>
  )
}

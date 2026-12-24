import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { PLACE_KINDS, type Place } from './model'

/** Arbre des lieux. Les chambres, étages et bâtiments de l'hébergement se modifient là-bas. */
export function Places() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState('')
  const [closing, setClosing] = useState('')
  const list = useHereQuery<Place[]>(`maintenance/locations?archived=${archived}`)
  const done = () => { setAdding(false); setEditing(''); setClosing('') }
  const save = useOrgMutation<Place[], { path: string; method?: string; body?: Record<string, unknown> }>(({ path, method, body }) => ({ path: `maintenance/locations${path}`, method, here: true, body }), done)
  const edit = canHere('equipment.edit')
  if (list.isPending) return <Loading />
  const rows = list.data ?? []
  const open = (set: (id: string) => void, id: string) => { save.reset(); done(); set(id) }
  return (
    <>
      {edit && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={() => { save.reset(); done(); setAdding(!adding) }}>{t('maintenance.newPlaceButton')}</Button>
          <Button disabled={save.isPending} onClick={() => save.mutate({ path: '/rooms' })}>{t('maintenance.refreshRooms')}</Button>
        </div>
      )}
      <ErrorMessage error={list.error ?? save.error} />
      {adding && <section><CardTitle>{t('maintenance.newPlaceButton')}</CardTitle><PlaceForm rows={rows} pending={save.isPending} onSubmit={(body) => save.mutate({ path: '', body })} /></section>}
      <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('maintenance.showArchived')}</label>
      {rows.length === 0 && <p>{t('maintenance.noPlace')}</p>}
      <ul className="divide-y">
        {rows.map((p) => (
          <li key={p.id} className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2" style={{ paddingLeft: `${p.depth * 1.5}rem` }}>
              <p className="flex flex-wrap items-center gap-2">
                <strong>{p.name}</strong>
                <span className="text-sm text-neutral-600">{t(`maintenance.placeKinds.${p.kind}`)}{p.equipment > 0 && ` · ${t('maintenance.equipmentCount', { count: p.equipment })}`}</span>
                {p.from_pms && <Badge tone="info">{t('maintenance.fromPms')}</Badge>}
                {p.status === 'archive' && <Badge>{t('maintenance.archived')}</Badge>}
              </p>
              {edit && !(p.from_pms && p.kind === 'chambre') && (
                <span className="flex flex-wrap gap-2">
                  {p.status === 'actif' && !p.from_pms && <Button aria-label={t('maintenance.editNamed', { name: p.name })} onClick={() => open(setEditing, p.id)}>{t('maintenance.edit')}</Button>}
                  {p.status === 'actif' && <Button aria-label={t('maintenance.archiveNamed', { name: p.name })} onClick={() => open(setClosing, p.id)}>{t('maintenance.archive')}</Button>}
                  {p.status === 'archive' && <Button aria-label={t('maintenance.reactivateNamed', { name: p.name })} disabled={save.isPending} onClick={() => save.mutate({ path: `/${p.id}/reactivate`, body: { version: p.version } })}>{t('maintenance.reactivate')}</Button>}
                </span>
              )}
            </div>
            {editing === p.id && <PlaceForm row={p} rows={rows} pending={save.isPending} onSubmit={(body) => save.mutate({ path: `/${p.id}`, method: 'PUT', body: { version: p.version, ...body } })} />}
            {closing === p.id && (
              <Form pending={save.isPending} error={null} submit={t('maintenance.archive')} onSubmit={(v) => save.mutate({ path: `/${p.id}/archive`, body: { version: p.version, move_to: v.move_to || null } })}>
                <p className="text-sm text-neutral-600">{t('maintenance.archivePlaceHelp')}</p>
                <Select name="move_to" label={t('maintenance.moveContentTo')} defaultValue="">
                  <option value="">{t('maintenance.emptyPlace')}</option>
                  {rows.filter((x) => x.status === 'actif' && !x.path.startsWith(p.path)).map((x) => <option key={x.id} value={x.id}>{x.path}</option>)}
                </Select>
              </Form>
            )}
          </li>
        ))}
      </ul>
    </>
  )
}

function PlaceForm({ row, rows, pending, onSubmit }: { row?: Place; rows: Place[]; pending: boolean; onSubmit: (body: Record<string, unknown>) => void }) {
  const { t } = useTranslation()
  return (
    <Form pending={pending} error={null} submit={t(row ? 'maintenance.save' : 'maintenance.create')} onSubmit={(v) => onSubmit({ name: v.name, kind: v.kind, parent_id: v.parent_id || null })}>
      <Field name="name" label={t('maintenance.name')} defaultValue={row?.name} maxLength={80} required />
      <Select name="kind" label={t('maintenance.placeKind')} defaultValue={row?.kind ?? 'local'}>{PLACE_KINDS.map((k) => <option key={k} value={k}>{t(`maintenance.placeKinds.${k}`)}</option>)}</Select>
      <Select name="parent_id" label={t('maintenance.placeParent')} defaultValue={row?.parent_id ?? ''}>
        <option value="">{t('maintenance.topLevel')}</option>
        {rows.filter((x) => x.status === 'actif' && x.kind !== 'chambre' && x.id !== row?.id).map((x) => <option key={x.id} value={x.id}>{x.path}</option>)}
      </Select>
    </Form>
  )
}

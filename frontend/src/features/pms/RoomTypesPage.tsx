import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

type RoomType = components['schemas']['RoomType']
type Amenity = components['schemas']['Amenity']

/** Nom repris sur les documents en anglais ; vide, le nom français sert. */
const english = (name?: string): Record<string, string> => (name?.trim() ? { en: name.trim() } : {})

/** E61 Types de chambres : ce que l'on vend, avec sa capacité (section 3.1). */
export function RoomTypesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useHereQuery<RoomType[]>(`pms/room-types${archived ? '?archived=1' : ''}`)
  const amenities = useHereQuery<Amenity[]>('pms/amenities')
  const create = useOrgMutation<RoomType, Record<string, string>>((v) => ({
    path: 'pms/room-types',
    here: true,
    body: {
      code: v.code,
      name: v.name,
      translations: english(v.name_en),
      max_adults: Number(v.max_adults),
      max_children: Number(v.max_children || 0),
      ...(v.max_occupancy ? { max_occupancy: Number(v.max_occupancy) } : {}),
      beds: v.beds ? [{ count: Number(v.bed_count || 1), size: v.beds }] : [],
      amenities: (amenities.data ?? []).filter((a) => v[`amenity_${a.code}`] === 'on').map((a) => a.code),
      description: v.description ?? '',
    },
  }))
  const status = useOrgMutation<RoomType, RoomType>((rt) => ({
    path: `pms/room-types/${rt.id}/${rt.status === 'actif' ? 'archive' : 'reactivate'}`,
    here: true,
  }))
  if (!establishmentId) return <AdminPage title={t('menu.pms.roomTypes')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pms.roomTypes')} loading={list.isPending} error={list.error}>
      <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('pms.showArchived')}</label>
      {list.data?.length === 0 && <p>{t('pms.noType')}</p>}
      <ul className="divide-y">
        {list.data?.map((rt) => (
          <li key={rt.id} className="space-y-1 py-2">
            <p>
              <strong>{rt.code}</strong> · {rt.name} · {t('pms.capacity', { adults: rt.max_adults, children: rt.max_children, total: rt.max_occupancy })}
              {' '}· {t('pms.sellable', { count: rt.sellable })}
              {rt.status === 'archive' && ` · ${t('pms.archived')}`}
            </p>
            <p className="text-sm text-neutral-600">
              {rt.beds.map((b) => `${b.count} × ${b.size}`).join(', ')}
              {rt.amenities.length > 0 && ` · ${rt.amenities.join(', ')}`}
            </p>
            {canHere('room.edit') && (
              <div className="flex gap-2">
                <Button onClick={() => setEditing(editing === rt.id ? null : rt.id)}>{t('pms.edit')}</Button>
                <Button onClick={() => status.mutate(rt)}>{t(rt.status === 'actif' ? 'pms.archive' : 'pms.reactivate')}</Button>
              </div>
            )}
            {editing === rt.id && <EditType roomType={rt} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
      <ErrorMessage error={status.error} />
      {canHere('room.create') && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('pms.newType')}</h2>
          <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('pms.create')}>
            <Field name="code" label={t('pms.code')} placeholder="DBL" required />
            <Field name="name" label={t('pms.name')} required />
            <Field name="name_en" label={t('pms.nameEnglish')} placeholder="Double room" maxLength={100} />
            <Field name="max_adults" type="number" min="1" defaultValue="2" label={t('pms.maxAdults')} required />
            <Field name="max_children" type="number" min="0" defaultValue="0" label={t('pms.maxChildren')} />
            <Field name="max_occupancy" type="number" min="1" label={t('pms.maxOccupancy')} />
            <Field name="bed_count" type="number" min="1" defaultValue="1" label={t('pms.bedCount')} />
            <Field name="beds" label={t('pms.bedSize')} placeholder="double" />
            <fieldset className="flex flex-wrap gap-3 text-sm">
              <legend className="font-medium">{t('pms.amenities')}</legend>
              {amenities.data?.map((a) => (
                <label key={a.code} className="flex gap-1"><input type="checkbox" name={`amenity_${a.code}`} /> {a.name}</label>
              ))}
            </fieldset>
            <Field name="description" label={t('pms.description')} />
          </Form>
        </section>
      )}
    </AdminPage>
  )
}

function EditType({ roomType, onDone }: { roomType: RoomType; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<RoomType, Record<string, string>>(
    (v) => ({
      path: `pms/room-types/${roomType.id}`,
      method: 'PATCH',
      here: true,
      body: {
        version: roomType.version,
        name: v.name,
        translations: { ...roomType.translations, en: undefined, ...english(v.name_en) },
        max_adults: Number(v.max_adults),
        max_children: Number(v.max_children),
        max_occupancy: Number(v.max_occupancy),
        description: v.description ?? '',
        display_order: Number(v.display_order || 0),
      },
    }),
    onDone,
  )
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
      <Field name="name" label={t('pms.name')} defaultValue={roomType.name} required />
      <Field name="name_en" label={t('pms.nameEnglish')} defaultValue={roomType.translations.en ?? ''} maxLength={100} />
      <Field name="max_adults" type="number" min="1" label={t('pms.maxAdults')} defaultValue={String(roomType.max_adults)} />
      <Field name="max_children" type="number" min="0" label={t('pms.maxChildren')} defaultValue={String(roomType.max_children)} />
      <Field name="max_occupancy" type="number" min="1" label={t('pms.maxOccupancy')} defaultValue={String(roomType.max_occupancy)} />
      <Field name="display_order" type="number" min="0" label={t('pms.displayOrder')} defaultValue={String(roomType.display_order)} />
      <Field name="description" label={t('pms.description')} defaultValue={roomType.description} />
    </Form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Field, Form } from '@/components/ui'
import {
  useOrganisation,
  useOrgMutation,
  useOrgQuery,
  type Establishment,
  type EstablishmentCreated,
  type LegalEntity,
  type Paginated,
  STATUSES,
  TYPES,
} from './api'
import { AdminPage, Select } from './shared'

/** E16 : liste des établissements, filtres par type et statut, création. */
export function EstablishmentsPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const [type, setType] = useState('')
  const [status, setStatus] = useState('')
  const query = new URLSearchParams({ type, status })
  const list = useOrgQuery<Establishment[]>(`establishments?${query}`)
  const all = useOrgQuery<Establishment[]>('establishments')
  const names = Object.fromEntries((all.data ?? []).map((e) => [e.id, e.name]))

  return (
    <AdminPage title={t('menu.establishments')} loading={list.isPending} error={list.error}>
      <div className="grid grid-cols-2 gap-2">
        <Select label={t('establishment.type')} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">{t('common.all')}</option>
          {TYPES.map((value) => (
            <option key={value} value={value}>
              {t(`establishmentType.${value}`)}
            </option>
          ))}
        </Select>
        <Select
          label={t('establishment.status')}
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">{t('common.all')}</option>
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {t(`establishmentStatus.${value}`)}
            </option>
          ))}
        </Select>
      </div>
      {list.data?.length === 0 && <p>{t('admin.noEstablishment')}</p>}
      <ul className="divide-y">
        {list.data?.map((establishment) => (
          <li key={establishment.id} className="py-2">
            <Link to={`/etablissements/${establishment.id}`} className="underline">
              {establishment.name}
            </Link>
            <span className="block text-sm text-neutral-600">
              {establishment.code} · {t(`establishmentType.${establishment.type}`)} ·{' '}
              {t(`establishmentStatus.${establishment.status}`)}
              {establishment.parent_id &&
                ` · ${t('establishment.attachedTo', { name: names[establishment.parent_id] ?? '' })}`}
            </span>
          </li>
        ))}
      </ul>
      {can('establishment.create') && <NewEstablishment parents={all.data ?? []} />}
    </AdminPage>
  )
}

function NewEstablishment({ parents }: { parents: Establishment[] }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const entities = useOrgQuery<Paginated<LegalEntity>>('legal-entities')
  const create = useOrgMutation<EstablishmentCreated, Record<string, string>>(
    (values) => ({
      path: 'establishments',
      body: { ...values, parent_id: values.parent_id || null },
    }),
    (created) =>
      navigate(`/etablissements/${created.id}`, {
        state: { suggested: created.suggested_modules },
      }),
  )
  const active = entities.data?.results.filter((e) => e.status === 'active') ?? []

  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('establishment.new')}</h2>
      {entities.data && active.length === 0 ? (
        <p>
          {t('establishment.needEntity')}{' '}
          <Link to="/entites" className="underline">
            {t('menu.legalEntities')}
          </Link>
        </p>
      ) : (
        <Form
          onSubmit={create.mutate}
          pending={create.isPending}
          error={create.error}
          submit={t('admin.create')}
        >
          <Field name="name" label={t('establishment.name')} required />
          <Field name="code" label={t('establishment.code')} required maxLength={20} />
          <Select name="type" label={t('establishment.type')} defaultValue="hotel">
            {TYPES.map((value) => (
              <option key={value} value={value}>
                {t(`establishmentType.${value}`)}
              </option>
            ))}
          </Select>
          <Select name="legal_entity_id" label={t('establishment.entity')} required>
            {active.map((entity) => (
              <option key={entity.id} value={entity.id}>
                {entity.legal_name}
              </option>
            ))}
          </Select>
          <Select name="parent_id" label={t('establishment.parent')} defaultValue="">
            <option value="">{t('establishment.noParent')}</option>
            {parents
              .filter((p) => !p.parent_id && p.status !== 'ferme')
              .map((parent) => (
                <option key={parent.id} value={parent.id}>
                  {parent.name}
                </option>
              ))}
          </Select>
          <Field name="address" label={t('establishment.address')} />
        </Form>
      )}
    </section>
  )
}

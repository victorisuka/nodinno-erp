import { useTranslation } from 'react-i18next'
import { Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation, useOrgQuery, type LegalEntity, type Paginated } from './api'
import { AdminPage } from './shared'

/** E15 : entités juridiques, liste et création (la modification suivra). */
export function LegalEntitiesPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const list = useOrgQuery<Paginated<LegalEntity>>('legal-entities')
  const create = useOrgMutation<LegalEntity, Record<string, string>>((values) => ({
    path: 'legal-entities',
    body: {
      legal_name: values.legal_name,
      legal_form: values.legal_form,
      legal_identifiers: [{ type: values.identifier_type, value: values.identifier_value }],
      head_office_address: values.head_office_address,
      accounting_currency: values.accounting_currency,
    },
  }))
  return (
    <AdminPage title={t('menu.legalEntities')} loading={list.isPending} error={list.error}>
      {list.data?.results.length === 0 && <p>{t('entity.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((entity) => (
          <li key={entity.id} className="py-2">
            {entity.legal_name}
            <span className="block text-sm text-neutral-600">
              {entity.legal_form} · {entity.accounting_currency} · {t(`entity.status.${entity.status}`)}
            </span>
          </li>
        ))}
      </ul>
      {can('legal_entity.create') && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('entity.new')}</h2>
          {create.isSuccess && <p role="status">{t('entity.created')}</p>}
          <Form
            onSubmit={create.mutate}
            pending={create.isPending}
            error={create.error}
            submit={t('admin.create')}
          >
            <Field name="legal_name" label={t('entity.name')} required />
            <Field name="legal_form" label={t('entity.form')} required />
            <Field name="identifier_type" label={t('entity.identifierType')} required />
            <Field name="identifier_value" label={t('entity.identifierValue')} required />
            <Field name="head_office_address" label={t('entity.address')} required />
            <Field
              name="accounting_currency"
              label={t('establishment.currency')}
              required
              maxLength={3}
            />
          </Form>
        </section>
      )}
    </AdminPage>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Button, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect, Select } from '@/features/admin/shared'

type Row = components['schemas']['CustomerRow']
type Customer = components['schemas']['Customer']
type Candidate = components['schemas']['Candidate']
type Page = { count: number; next: string | null; results: Row[] }

/** E40 : liste des clients, recherche sans accents, création rapide (spécifications 3.2). */
export function CustomersPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ q, kind, status, page: String(page) })
  const list = useHereQuery<Page>(`socle/customers?${query}`)

  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.customers')}>
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  return (
    <AdminPage title={t('menu.socle.customers')} loading={list.isPending} error={list.error}>
      <Field
        label={t('customers.search')}
        type="search"
        value={q}
        placeholder={t('customers.searchHint')}
        onChange={(e) => {
          setQ(e.target.value)
          setPage(1)
        }}
      />
      <div className="grid grid-cols-2 gap-3">
        <Select label={t('customers.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">{t('common.all')}</option>
          <option value="personne">{t('customers.kinds.personne')}</option>
          <option value="societe">{t('customers.kinds.societe')}</option>
        </Select>
        <Select label={t('customers.status')} value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">{t('customers.statuses.actif')}</option>
          <option value="archive">{t('customers.statuses.archive')}</option>
        </Select>
      </div>
      {list.data?.results.length === 0 && <p>{t('customers.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <Link to={`/clients/${row.id}`} className="underline">
              {row.name}
            </Link>
            <span className="block text-sm text-neutral-600">
              {row.number} · {t(`customers.kinds.${row.kind}`)}
              {row.phone && ` · ${row.phone}`}
              {row.email && ` · ${row.email}`}
            </span>
          </li>
        ))}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
            {t('common.previous')}
          </Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
      {canHere('customer.create') && <QuickCreate />}
    </AdminPage>
  )
}

/** Création rapide : un nom et un téléphone suffisent ; les doublons sont proposés. */
function QuickCreate() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [kind, setKind] = useState('personne')
  const [pending, setPending] = useState<Record<string, unknown> | null>(null)
  const create = useOrgMutation<Customer, Record<string, unknown>>(
    (body) => ({ path: 'socle/customers', body, here: true }),
    (customer) => navigate(`/clients/${customer.id}`),
  )
  const candidates =
    create.error instanceof ApiError && create.error.code === 'DOUBLON_PROBABLE'
      ? (create.error.data.candidates as Candidate[])
      : []

  function submit(values: Record<string, string>) {
    const contacts = [
      values.phone && { channel: 'telephone', value: values.phone },
      values.email && { channel: 'email', value: values.email },
    ].filter(Boolean)
    const body =
      kind === 'societe'
        ? { kind, category: 'societe', company_name: values.company_name, language: values.language, contacts }
        : { kind, first_name: values.first_name, last_name: values.last_name, language: values.language, contacts }
    setPending(body)
    create.mutate(body)
  }

  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('customers.new')}</h2>
      <Select label={t('customers.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
        <option value="personne">{t('customers.kinds.personne')}</option>
        <option value="societe">{t('customers.kinds.societe')}</option>
      </Select>
      {candidates.length > 0 ? (
        <div role="alert" className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{t('customers.duplicate')}</p>
          <ul>
            {candidates.map((c) => (
              <li key={c.id}>
                <Link to={`/clients/${c.id}`} className="underline">
                  {c.name} ({c.number})
                </Link>{' '}
                · {c.reasons.map((r) => t(`customers.reasons.${r}`)).join(', ')}
              </li>
            ))}
          </ul>
          <Button onClick={() => pending && create.mutate({ ...pending, force: true })}>
            {t('customers.createAnyway')}
          </Button>
        </div>
      ) : (
        <Form
          key={kind}
          onSubmit={submit}
          pending={create.isPending}
          error={create.error}
          submit={t('admin.create')}
        >
          {kind === 'societe' ? (
            <Field name="company_name" label={t('customers.companyName')} required />
          ) : (
            <>
              <Field name="first_name" label={t('profile.firstName')} />
              <Field name="last_name" label={t('profile.lastName')} required />
            </>
          )}
          <Field name="phone" type="tel" label={t('establishment.phone')} placeholder="081 234 5678" />
          <Field name="email" type="email" label={t('login.email')} />
          <LanguageSelect name="language" label={t('customers.language')} inherit={t('customers.hotelLanguage')} />
        </Form>
      )}
    </section>
  )
}

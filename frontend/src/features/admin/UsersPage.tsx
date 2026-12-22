import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation, useOrgQuery, type UserCreated, type UserPage, readAssignment } from './api'
import { AssignmentFields } from './AssignmentFields'
import { AdminPage, Select } from './shared'

/** E19 (liste) et E20 (création). */
export function UsersPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [creating, setCreating] = useState(false)
  const query = new URLSearchParams({ search, page: String(page) })
  const users = useOrgQuery<UserPage>(`users?${query}`)

  return (
    <AdminPage title={t('admin.users')} loading={users.isPending} error={users.error}
      actions={can('user.create') && can('role.assign') && (
        <Button variant={creating ? 'secondary' : 'primary'} onClick={() => setCreating(!creating)}>
          {t(creating ? 'common.cancel' : 'admin.newUser')}
        </Button>
      )}
    >
      {creating && <NewUser />}
      <Field
        label={t('admin.search')}
        type="search"
        value={search}
        onChange={(event) => {
          setSearch(event.target.value)
          setPage(1)
        }}
      />
      {users.data?.results.length === 0 && <p>{t('admin.noUser')}</p>}
      <ul className="divide-y">
        {users.data?.results.map((user) => (
          <li key={user.id} className="py-2">
            <Link to={`/utilisateurs/${user.id}`} className="underline">
              {user.first_name} {user.last_name}
            </Link>
            <span className="block text-sm text-neutral-600">
              {user.email ?? user.local_username} · {t(`status.${user.status}`)}
            </span>
          </li>
        ))}
      </ul>
      {users.data && (page > 1 || users.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
            {t('common.previous')}
          </Button>
          <Button disabled={!users.data.next} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
    </AdminPage>
  )
}

function NewUser() {
  const { t } = useTranslation()
  const [kind, setKind] = useState('email')
  const [ids, setIds] = useState<string[]>([])
  const create = useOrgMutation<UserCreated, Record<string, string>>((values) => ({
    path: 'users',
    body: {
      first_name: values.first_name,
      last_name: values.last_name,
      job_title: values.job_title,
      [kind]: values[kind],
      assignment: readAssignment(values, ids),
    },
  }))

  if (create.data) {
    return (
      <div className="space-y-2" role="status">
        <p>{t(create.data.provisional_password ? 'admin.accountCreated' : 'admin.invited')}</p>
        {create.data.provisional_password && (
          <p className="font-mono text-lg">{create.data.provisional_password}</p>
        )}
        <Button onClick={() => create.reset()}>{t('admin.another')}</Button>
      </div>
    )
  }

  return (
    <Form
      onSubmit={create.mutate}
      pending={create.isPending}
      error={create.error}
      submit={t('admin.create')}
    >
      <Field name="first_name" label={t('profile.firstName')} required />
      <Field name="last_name" label={t('profile.lastName')} required />
      <Field name="job_title" label={t('admin.jobTitle')} />
      <Select label={t('admin.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
        <option value="email">{t('admin.byEmail')}</option>
        <option value="username">{t('admin.local')}</option>
      </Select>
      {kind === 'email' ? (
        <Field key="email" name="email" type="email" label={t('login.email')} required />
      ) : (
        <Field key="username" name="username" label={t('login.username')} required />
      )}
      <AssignmentFields selected={ids} onSelect={setIds} />
    </Form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import {
  useOrganisation,
  useOrgMutation,
  useOrgQuery,
  type Group,
  type Impact,
  type Permission,
  type Role,
  type RoleDetail,
} from './api'
import { AdminPage } from './shared'

/** E23 : liste des rôles. */
export function RolesPage() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const navigate = useNavigate()
  const roles = useOrgQuery<Role[]>('roles')
  const create = useOrgMutation<RoleDetail, Record<string, string>>(
    (values) => ({ path: 'roles', body: { name: values.name, permissions: {} } }),
    (role) => navigate(`/roles/${role.id}`),
  )
  return (
    <AdminPage title={t('admin.roles')} loading={roles.isPending} error={roles.error}>
      <ul className="divide-y">
        {roles.data?.map((role) => (
          <li key={role.id} className="py-2">
            <Link to={`/roles/${role.id}`} className="underline">
              {role.name}
            </Link>
            <span className="block text-sm text-neutral-600">
              {t('admin.people', { count: role.people ?? 0 })}
              {role.is_locked && ` · ${t('admin.locked')}`}
              {role.status === 'archive' && ` · ${t('admin.archived')}`}
            </span>
          </li>
        ))}
      </ul>
      {can('role.create') && (
        <Form
          onSubmit={create.mutate}
          pending={create.isPending}
          error={create.error}
          submit={t('admin.newRole')}
        >
          <Field name="name" label={t('admin.roleName')} required />
        </Form>
      )}
    </AdminPage>
  )
}

/** E24 : éditeur de rôle. */
export function RolePage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const role = useOrgQuery<RoleDetail>(`roles/${id}`)
  const permissions = useOrgQuery<Permission[]>('permissions')
  const groups = useOrgQuery<Group[]>('permission-groups')
  return (
    <AdminPage
      title={role.data?.name ?? t('admin.roles')}
      back="/roles"
      loading={role.isPending || permissions.isPending || groups.isPending}
      error={role.error ?? permissions.error ?? groups.error}
    >
      {role.data && permissions.data && groups.data && (
        <Editor key={id} role={role.data} permissions={permissions.data} groups={groups.data} />
      )}
    </AdminPage>
  )
}

function Editor({
  role,
  permissions,
  groups,
}: {
  role: RoleDetail
  permissions: Permission[]
  groups: Group[]
}) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const navigate = useNavigate()
  const [name, setName] = useState(role.name)
  const [granted, setGranted] = useState<Record<string, string | null>>(role.permissions)
  const [chosen, setChosen] = useState<string[]>(role.groups)
  const readOnly = role.is_locked || role.status === 'archive' || !can('role.edit')
  const body = { name, description: role.description, permissions: granted, groups: chosen }

  const impact = useOrgMutation<Impact, void>(() => ({ path: `roles/${role.id}/impact`, body }))
  const save = useOrgMutation<RoleDetail, void>(
    () => ({ path: `roles/${role.id}`, method: 'PATCH', body }),
    () => impact.reset(),
  )
  const archive = useOrgMutation<void, void>(
    () => ({ path: `roles/${role.id}/archive` }),
    () => navigate('/roles'),
  )

  function toggle(code: string, checked: boolean) {
    const next = { ...granted }
    if (checked) next[code] = null
    else delete next[code]
    setGranted(next)
    impact.reset()
  }

  return (
    <div className="space-y-4">
      {role.is_locked && <p>{t('admin.lockedRole')}</p>}
      <Field
        label={t('admin.roleName')}
        value={name}
        disabled={readOnly}
        onChange={(event) => setName(event.target.value)}
      />
      <fieldset disabled={readOnly} className="space-y-1">
        <legend className="text-lg font-medium">{t('admin.groups')}</legend>
        {groups.map((group) => (
          <label key={group.code} className="flex gap-2">
            <input
              type="checkbox"
              checked={chosen.includes(group.code)}
              onChange={(event) => {
                setChosen(
                  event.target.checked
                    ? [...chosen, group.code]
                    : chosen.filter((c) => c !== group.code),
                )
                impact.reset()
              }}
            />
            {group.name}
          </label>
        ))}
      </fieldset>
      {[...new Set(permissions.map((p) => p.module))].map((module) => (
        <fieldset key={module} disabled={readOnly} className="space-y-1">
          <legend className="text-lg font-medium">{t(`modules.${module}`)}</legend>
          {permissions
            .filter((p) => p.module === module)
            .map((permission) => (
              <div key={permission.code} className="flex items-center gap-2">
                <label className="flex grow gap-2">
                  <input
                    type="checkbox"
                    checked={permission.code in granted}
                    onChange={(event) => toggle(permission.code, event.target.checked)}
                  />
                  <code>{permission.code}</code>
                </label>
                {permission.accepts_limit && permission.code in granted && (
                  <input
                    type="number"
                    min="0"
                    aria-label={t('admin.limitFor', { permission: permission.code })}
                    placeholder={t('admin.noLimit')}
                    value={granted[permission.code] ?? ''}
                    onChange={(event) => {
                      setGranted({ ...granted, [permission.code]: event.target.value || null })
                      impact.reset()
                    }}
                    className="w-32 rounded border border-neutral-400 px-2"
                  />
                )}
              </div>
            ))}
        </fieldset>
      ))}
      {!readOnly && (
        <div className="space-y-2">
          {impact.data && (
            <div role="status">
              <p>{t('admin.people', { count: impact.data.people })}</p>
              <p>{t('admin.gained', { list: impact.data.gained.join(', ') || '—' })}</p>
              <p>{t('admin.lost', { list: impact.data.lost.join(', ') || '—' })}</p>
            </div>
          )}
          <ErrorMessage error={impact.error ?? save.error ?? archive.error} />
          {save.isSuccess && <p role="status">{t('admin.roleSaved')}</p>}
          {/* L'impact s'affiche avant que l'enregistrement soit proposé (spécifications 8.2). */}
          {impact.data ? (
            <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>
              {t('profile.save')}
            </Button>
          ) : (
            <Button disabled={impact.isPending} onClick={() => impact.mutate()}>
              {t('admin.preview')}
            </Button>
          )}
          {can('role.archive') && (
            <Button
              variant="danger" className="ml-2"
              onClick={() => {
                if (window.confirm(t('confirm.archive', { name: role.name }))) archive.mutate()
              }}
            >
              {t('actions.archive')}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

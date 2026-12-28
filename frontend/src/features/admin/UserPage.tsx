import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { Button, ErrorMessage, Form } from '@/components/ui'
import {
  useOrganisation,
  useOrgMutation,
  useOrgQuery,
  readAssignment,
  type Assignment,
  type Effective,
  type Establishment,
  type User,
} from './api'
import { AssignmentFields } from './AssignmentFields'
import { AdminPage } from './shared'

/** E21 (fiche utilisateur) et E22 (droits effectifs). */
export function UserPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { can, membershipId } = useOrganisation()
  const user = useOrgQuery<User>(`users/${id}`)
  const assignments = useOrgQuery<Assignment[]>(`users/${id}/role-assignments`)
  const effective = useOrgQuery<Effective[]>(`users/${id}/effective-permissions`)
  const establishments = useOrgQuery<Establishment[]>('establishments')
  const [ids, setIds] = useState<string[]>([])
  const self = id === membershipId

  const assign = useOrgMutation<{ warnings: string[] }, Record<string, string>>((values) => ({
    path: `users/${id}/role-assignments`,
    body: readAssignment(values, ids),
  }))
  const remove = useOrgMutation<void, string>((assignmentId) => ({
    path: `role-assignments/${assignmentId}`,
    method: 'DELETE',
  }))
  const action = useOrgMutation<{ provisional_password?: string } | undefined, string>((name) => ({
    path: `users/${id}/${name}`,
  }))

  const names = (wanted: string[]) =>
    wanted.map((w) => establishments.data?.find((e) => e.id === w)?.name ?? w).join(', ')
  const status = user.data?.status
  // Fin fixée par un départ : l'administrateur rouvre l'accès d'une personne de retour.
  const ends = user.data?.access_ends_at
  const [now] = useState(Date.now)
  const over = !!ends && Date.parse(ends) <= now
  const actions = [
    { name: 'suspend', permission: 'user.suspend', show: status === 'active' },
    { name: 'reactivate', permission: 'user.suspend', show: status === 'suspendue' || (status === 'active' && over) },
    { name: 'revoke', permission: 'user.suspend', show: status !== 'revoquee' },
    { name: 'resend-invitation', permission: 'user.create', show: status === 'invitee' && !!user.data?.email },
    {
      name: 'reset-password',
      permission: 'user.reset_password',
      show: !!user.data?.local_username && status !== 'revoquee',
    },
  ].filter((a) => !self && a.show && can(a.permission))

  return (
    <AdminPage
      title={user.data ? `${user.data.first_name} ${user.data.last_name}` : t('admin.users')}
      back="/utilisateurs"
      loading={user.isPending}
      error={user.error}
    >
      {user.data && (
        <p>
          {user.data.email ?? user.data.local_username} · {t(`status.${user.data.status}`)}
          {ends && ` · ${t(over ? 'admin.accessOver' : 'admin.accessEnds', { date: new Date(ends).toLocaleString() })}`}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {actions.map(({ name }) => (
          <Button
            key={name}
            disabled={action.isPending}
            onClick={() => {
              // Une action destructrice nomme l'objet et l'effet avant d'agir.
              const question = t(`confirm.${name}`, {
                name: `${user.data?.first_name} ${user.data?.last_name}`,
              })
              if (window.confirm(question)) action.mutate(name)
            }}
          >
            {t(`actions.${name}`)}
          </Button>
        ))}
      </div>
      <ErrorMessage error={action.error} />
      {action.data?.provisional_password && (
        <p role="status">
          {t('admin.newProvisional')}{' '}
          <span className="font-mono">{action.data.provisional_password}</span>
        </p>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t('admin.roles')}</h2>
        {assignments.data?.length === 0 && <p>{t('admin.noRole')}</p>}
        <ul className="divide-y">
          {assignments.data?.map((assignment) => (
            <li key={assignment.id} className="flex justify-between gap-2 py-2">
              <span>
                {assignment.role_name} ·{' '}
                {assignment.scope === 'organisation'
                  ? t('admin.wholeOrganisation')
                  : names(assignment.establishment_ids)}
                {assignment.valid_to && ` · ${t('admin.untilDate', { date: new Date(assignment.valid_to).toLocaleDateString() })}`}
              </span>
              {!self && can('role.assign') && (
                <button type="button" className="underline" onClick={() => remove.mutate(assignment.id)}>
                  {t('admin.remove')}
                </button>
              )}
            </li>
          ))}
        </ul>
        <ErrorMessage error={remove.error} />
        {!self && can('role.assign') && status !== 'revoquee' && (
          <>
            {assign.data?.warnings.map((warning) => (
              <p key={warning} role="status" className="text-amber-700">
                {t('admin.risk', { pair: warning })}
              </p>
            ))}
            <Form
              onSubmit={assign.mutate}
              pending={assign.isPending}
              error={assign.error}
              submit={t('admin.addRole')}
            >
              <AssignmentFields selected={ids} onSelect={setIds} />
            </Form>
          </>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('admin.effective')}</h2>
        {effective.data?.length === 0 && <p>{t('admin.noRight')}</p>}
        <ul className="divide-y text-sm">
          {effective.data?.map((row) => (
            <li key={`${row.permission}-${row.role}-${row.establishment_ids.join()}`} className="py-1">
              <code>{row.permission}</code> · {row.role} ·{' '}
              {row.everywhere ? t('admin.wholeOrganisation') : names(row.establishment_ids)}
              {row.limit !== null && ` · ${t('admin.limit', { value: Number(row.limit) })}`}
            </li>
          ))}
        </ul>
      </section>
      {can('session.view') && <MemberSessions id={id} self={self} />}
    </AdminPage>
  )
}

function MemberSessions({ id, self }: { id: string; self: boolean }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const sessions = useOrgQuery<{ id: string; user_agent: string; last_seen_at: string }[]>(
    `users/${id}/sessions`,
  )
  const revoke = useOrgMutation<{ revoked: number }, void>(() => ({
    path: `users/${id}/sessions/revoke`,
  }))
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('sessions.title')}</h2>
      {sessions.data?.length === 0 && <p>{t('sessions.none')}</p>}
      <ul className="divide-y text-sm">
        {sessions.data?.map((session) => (
          <li key={session.id} className="py-1">
            {session.user_agent || t('sessions.unknownDevice')} ·{' '}
            {t('sessions.lastSeen', { date: new Date(session.last_seen_at).toLocaleString() })}
          </li>
        ))}
      </ul>
      {!self && can('session.revoke') && !!sessions.data?.length && (
        <Button
          variant="danger"
          disabled={revoke.isPending}
          onClick={() => {
            if (window.confirm(t('sessions.confirmAll'))) revoke.mutate()
          }}
        >
          {t('sessions.closeAll')}
        </Button>
      )}
      <ErrorMessage error={sessions.error ?? revoke.error} />
    </section>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import type { Family, Team, Teams } from './model'

/** Familles d'équipements (types de problème) et équipes. */
export function MaintenanceConfigPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const title = t('menu.maintenance.config')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage title={title} subtitle={t('maintenance.configHelp')}><Families /><TeamList /></AdminPage>
}

function Families() {
  const { t } = useTranslation()
  const list = useHereQuery<Family[]>('maintenance/families')
  const [editing, setEditing] = useState('')
  const [round, setRound] = useState(0)
  const save = useOrgMutation<Family, { row?: Family; name: string; archived?: boolean }>(({ row, name, archived = false }) => ({
    path: `maintenance/families${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true, body: row ? { name, archived, version: row.version } : { name },
  }), () => { setEditing(''); setRound(round + 1) })
  if (list.isPending) return <Loading />
  return (
    <section className="space-y-4">
      <CardTitle>{t('maintenance.families')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('maintenance.familiesHelp')}</p>
      <ErrorMessage error={list.error ?? save.error} />
      <ul className="divide-y">
        {list.data?.map((f) => (
          <li key={f.id} className="space-y-2 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>{f.name} {f.status === 'archive' && <Badge>{t('maintenance.archived')}</Badge>}</span>
              <span className="flex gap-2">
                {f.status === 'actif' && <Button aria-label={t('maintenance.editNamed', { name: f.name })} onClick={() => setEditing(editing === f.id ? '' : f.id)}>{t('maintenance.edit')}</Button>}
                <Button aria-label={t(f.status === 'actif' ? 'maintenance.archiveNamed' : 'maintenance.reactivateNamed', { name: f.name })} disabled={save.isPending} onClick={() => save.mutate({ row: f, name: f.name, archived: f.status === 'actif' })}>{t(f.status === 'actif' ? 'maintenance.archive' : 'maintenance.reactivate')}</Button>
              </span>
            </div>
            {editing === f.id && <Form pending={save.isPending} error={null} submit={t('maintenance.save')} onSubmit={(v) => save.mutate({ row: f, name: v.name })}><Field name="name" label={t('maintenance.name')} defaultValue={f.name} maxLength={60} required /></Form>}
          </li>
        ))}
      </ul>
      <Form key={round} pending={save.isPending} error={null} submit={t('maintenance.addFamily')} onSubmit={(v) => save.mutate({ name: v.name })}><Field name="name" label={t('maintenance.newFamily')} maxLength={60} required /></Form>
    </section>
  )
}

function TeamList() {
  const { t } = useTranslation()
  const list = useHereQuery<Teams>('maintenance/teams')
  const [editing, setEditing] = useState('')
  const save = useOrgMutation<Teams, { row?: Team; name: string; user_ids: string[]; archived?: boolean }>(({ row, name, user_ids, archived = false }) => ({
    path: `maintenance/teams${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true, body: row ? { name, user_ids, archived, version: row.version } : { name, user_ids },
  }), () => setEditing(''))
  if (!list.data) return list.error ? <ErrorMessage error={list.error} /> : <Loading />
  const { teams, technicians } = list.data
  return (
    <section className="space-y-4">
      <CardTitle action={technicians.length > 0 && <Button onClick={() => setEditing(editing === 'new' ? '' : 'new')}>{t('maintenance.newTeam')}</Button>}>{t('maintenance.teams')}</CardTitle>
      {technicians.length === 0 && <p>{t('maintenance.noTechnician')}</p>}
      <ErrorMessage error={save.error} />
      {editing === 'new' && <TeamForm people={technicians} pending={save.isPending} onSubmit={(v) => save.mutate(v)} />}
      {teams.length === 0 && <p>{t('maintenance.noTeam')}</p>}
      <ul className="divide-y">
        {teams.map((team) => (
          <li key={team.id} className="space-y-2 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p><strong>{team.name}</strong> {team.status === 'archive' && <Badge>{t('maintenance.archived')}</Badge>}</p>
                <p className="text-sm text-neutral-600">{team.members.map((m) => m.name).join(', ') || t('maintenance.emptyTeam')}</p>
              </div>
              <span className="flex gap-2">
                {team.status === 'actif' && <Button aria-label={t('maintenance.editNamed', { name: team.name })} onClick={() => setEditing(editing === team.id ? '' : team.id)}>{t('maintenance.edit')}</Button>}
                <Button aria-label={t(team.status === 'actif' ? 'maintenance.archiveNamed' : 'maintenance.reactivateNamed', { name: team.name })} disabled={save.isPending} onClick={() => save.mutate({ row: team, name: team.name, user_ids: team.members.map((m) => m.id), archived: team.status === 'actif' })}>{t(team.status === 'actif' ? 'maintenance.archive' : 'maintenance.reactivate')}</Button>
              </span>
            </div>
            {/* Une personne qui n'est plus technicienne reste proposée, pour pouvoir la retirer. */}
            {editing === team.id && <TeamForm team={team} people={[...technicians, ...team.members.filter((m) => !technicians.some((p) => p.id === m.id))]} pending={save.isPending} onSubmit={(v) => save.mutate({ row: team, ...v })} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function TeamForm({ team, people, pending, onSubmit }: { team?: Team; people: Teams['technicians']; pending: boolean; onSubmit: (values: { name: string; user_ids: string[] }) => void }) {
  const { t } = useTranslation()
  const [chosen, setChosen] = useState(new Set(team?.members.map((m) => m.id)))
  return (
    <Form pending={pending || chosen.size === 0} error={null} submit={t(team ? 'maintenance.save' : 'maintenance.create')} onSubmit={(v) => onSubmit({ name: v.name, user_ids: [...chosen] })}>
      <Field name="name" label={t('maintenance.teamName')} defaultValue={team?.name} maxLength={60} required />
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t('maintenance.members')}</legend>
        {people.map((p) => (
          <label key={p.id} className="flex gap-2">
            <input type="checkbox" checked={chosen.has(p.id)} onChange={(e) => {
              const next = new Set(chosen)
              if (e.target.checked) next.add(p.id)
              else next.delete(p.id)
              setChosen(next)
            }} /> {p.name}
          </label>
        ))}
      </fieldset>
    </Form>
  )
}

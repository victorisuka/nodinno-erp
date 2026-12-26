import { useTranslation } from 'react-i18next'
import { CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import type { Teams } from './sheet'

/** Qui reçoit quelle partie des fiches. */
export function TeamsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Teams>('events/teams')
  const title = t('menu.banquets.teams')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}>
      {found.data && (
        <>
          <p>{t('banquets.teams.help')}</p>
          {found.data.teams.map((row) => <TeamCard key={row.team} row={row} people={found.data.people} />)}
        </>
      )}
    </AdminPage>
  )
}

function TeamCard({ row, people }: { row: Teams['teams'][number]; people: Teams['people'] }) {
  const { t } = useTranslation()
  const save = useOrgMutation<Teams, string[]>((user_ids) => ({ path: 'events/teams', method: 'PUT', here: true, body: { team: row.team, user_ids } }))
  const ids = row.members.map((m) => m.id)
  // Une personne qui a perdu le droit reste visible, pour pouvoir la retirer.
  const listed = [...people, ...row.members.filter((m) => !people.some((p) => p.id === m.id))]
  return (
    <section className="space-y-2">
      <CardTitle>{t(`banquets.sheet.teams.${row.team}`)}</CardTitle>
      <p className="text-sm text-neutral-600">{t(`banquets.teams.reads.${row.team}`)}</p>
      {listed.length === 0 && <p>{t('banquets.teams.nobody')}</p>}
      <fieldset disabled={save.isPending} className="flex flex-wrap gap-x-6">
        <legend className="sr-only">{t(`banquets.sheet.teams.${row.team}`)}</legend>
        {listed.map((p) => <Tick key={p.id} label={p.name} checked={ids.includes(p.id)} onChange={(on) => save.mutate(on ? [...ids, p.id] : ids.filter((id) => id !== p.id))} />)}
      </fieldset>
      <ErrorMessage error={save.error} />
    </section>
  )
}

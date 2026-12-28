import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { OwnerFields } from './JourneysPage'
import { JOURNEY_KINDS, type JourneyStep, type JourneySteps } from './model'

type Kind = (typeof JOURNEY_KINDS)[number]
type Values = Record<string, unknown> & { row?: JourneyStep }

/** Tâches types d'une arrivée et d'un départ, pour toutes les fonctions ou une seule (8.3). */
export function JourneyStepsConfig() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const [archived, setArchived] = useState(false)
  const found = useHereQuery<JourneySteps>('hr/journey-steps')
  const done = () => setOpen('')
  const save = useOrgMutation<JourneySteps, Values>(({ row, ...body }) => ({ path: row ? `hr/journey-steps/${row.id}` : 'hr/journey-steps', method: row ? 'PUT' : 'POST', here: true, body: { ...body, ...(row && { version: row.version }) } }), done)
  const adopt = useOrgMutation<JourneySteps, Kind>((kind) => ({ path: 'hr/journey-steps/adopt', here: true, body: { kind } }))
  const toggle = (key: string) => { save.reset(); setOpen(open === key ? '' : key) }
  const data = found.data
  const values = (s: JourneyStep) => ({ label: s.label, position_id: s.position_id, owner: s.owner, person_id: s.person_id, offset_days: s.offset_days ?? 0 })
  return (
    <section className="space-y-5">
      <CardTitle>{t('hr.steps.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.steps.help')}</p>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error ?? adopt.error ?? (open ? null : save.error)} />
      {data && JOURNEY_KINDS.map((kind) => {
        const rows = data.steps.filter((s) => s.kind === kind && (archived || s.status === 'actif'))
        const form = (row?: JourneyStep) => <StepForm data={data} row={row} pending={save.isPending} error={save.error} onSave={(v) => save.mutate({ ...v, ...(row ? { row } : { kind }) })} />
        return (
          <div key={kind} className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-semibold">{t(`hr.steps.kinds.${kind}`)}</h3>
              <span className="flex flex-wrap gap-2">
                {data.proposed.includes(kind) && <Button aria-label={t('hr.steps.adoptNamed', { name: t(`hr.steps.kinds.${kind}`) })} disabled={adopt.isPending} onClick={() => adopt.mutate(kind)}>{t('hr.steps.adopt')}</Button>}
                <Button aria-label={t('hr.steps.addNamed', { name: t(`hr.steps.kinds.${kind}`) })} onClick={() => toggle(kind)}>{t(open === kind ? 'common.cancel' : 'hr.steps.add')}</Button>
              </span>
            </div>
            {open === kind && form()}
            {rows.length === 0 && open !== kind && <p>{t('hr.steps.none')}</p>}
            <ul className="divide-y">
              {rows.map((s) => (
                <li key={s.id} className="space-y-3 py-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p><strong>{s.label}</strong> {s.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>}</p>
                      <p className="text-sm text-neutral-600">{[
                        s.owner === 'personne' ? data.people.find((p) => p.id === s.person_id)?.name ?? t('hr.journeys.owners.personne') : t(`hr.journeys.owners.${s.owner}`),
                        when(t, kind, s.offset_days ?? 0),
                        s.position_id && data.positions.find((p) => p.id === s.position_id)?.name,
                      ].filter(Boolean).join(' · ')}</p>
                    </div>
                    <span className="flex gap-2">
                      {s.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: s.label })} onClick={() => toggle(s.id)}>{t(open === s.id ? 'common.cancel' : 'hr.edit')}</Button>}
                      <Button aria-label={t(s.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: s.label })} disabled={save.isPending} onClick={() => save.mutate({ ...values(s), row: s, archived: s.status === 'actif' })}>{t(s.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>
                    </span>
                  </div>
                  {open === s.id && form(s)}
                </li>
              ))}
            </ul>
          </div>
        )
      })}
      {data?.steps.some((s) => s.status === 'archive') && <Tick label={t('hr.config.showArchived')} checked={archived} onChange={setArchived} />}
    </section>
  )
}

function when(t: ReturnType<typeof useTranslation>['t'], kind: Kind, offset: number) {
  if (offset === 0) return t(`hr.steps.sameDay.${kind}`)
  return t(offset < 0 ? 'hr.steps.before' : 'hr.steps.after', { count: Math.abs(offset) })
}

function StepForm({ data, row, pending, error, onSave }: { data: JourneySteps; row?: JourneyStep; pending: boolean; error: unknown; onSave: (values: Record<string, unknown>) => void }) {
  const { t } = useTranslation()
  const [owner, setOwner] = useState<string>(row?.owner ?? 'rh')
  return (
    <div className="card">
      <Form pending={pending} error={error} submit={t('hr.save')}
        onSubmit={(v) => onSave({ label: v.label, owner, person_id: v.person_id || null, position_id: v.position_id || null, offset_days: Number(v.offset_days) })}>
        <Field name="label" label={t('hr.journeys.task')} defaultValue={row?.label} maxLength={200} required />
        <OwnerFields owner={owner} onOwner={setOwner} people={data.people} person={row?.person_id} />
        <Field name="offset_days" type="number" min={-365} max={365} label={t('hr.steps.offset')} defaultValue={row?.offset_days ?? 0} required />
        <Select name="position_id" label={t('hr.position')} defaultValue={row?.position_id ?? ''}>
          <option value="">{t('hr.allPositions')}</option>
          {data.positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      </Form>
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { SKILL_TONES, isoToday, type SkillsMatrix, type Training, type TrainingOptions, type TrainingSession } from './model'
import { HrPage } from './shared'

/** E230 : qui est formé à quoi, séances et catalogue (8.1). */
export function TrainingsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <HrPage title={t('menu.hr.trainings')} subtitle={t('hr.trainings.help')}>
      <Matrix />
      {canHere('training.manage') && <><Sessions /><Catalogue /></>}
    </HrPage>
  )
}

function Matrix() {
  const { t } = useTranslation()
  const [day, setDay] = useState(isoToday())
  const [department, setDepartment] = useState('')
  const [working, setWorking] = useState(false)
  const [training, setTraining] = useState('')
  const found = useHereQuery<SkillsMatrix>(`hr/skills-matrix?day=${day}&working=${working}${department && `&department=${department}`}`, !!day)
  const data = found.data
  // « Qui, dans l'équipe de ce soir, est secouriste ? » : une formation choisie ne garde que les personnes à jour.
  const people = data?.people.filter((p) => !training || p.cells.some((c) => c.training_id === training && (c.state === 'valable' || c.state === 'bientot'))) ?? []
  const columns = data?.trainings.filter((x) => (training ? x.id === training : data.people.some((p) => p.cells.some((c) => c.training_id === x.id)))) ?? []
  return (
    <section className="space-y-4">
      <CardTitle>{t('hr.trainings.matrix')}</CardTitle>
      <div className="form-grid">
        <Field label={t('hr.trainings.day')} type="date" value={day} onChange={(e) => setDay(e.target.value)} required />
        <Select label={t('hr.department')} value={department} onChange={(e) => setDepartment(e.target.value)}>
          <option value="">{t('hr.allDepartments')}</option>
          {data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>
        <Select label={t('hr.trainings.upToDate')} value={training} onChange={(e) => setTraining(e.target.value)}>
          <option value="">{t('hr.trainings.everyone')}</option>
          {data?.trainings.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
      </div>
      <Tick label={t('hr.trainings.working')} checked={working} onChange={setWorking} />
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && people.length === 0 && <p>{t(training ? 'hr.trainings.nobodyTrained' : 'hr.trainings.nobody')}</p>}
      {people.length > 0 && columns.length === 0 && <p>{t('hr.trainings.nothing')}</p>}
      {people.length > 0 && columns.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead><tr><th scope="col" className="p-2">{t('hr.employee')}</th>{columns.map((x) => <th key={x.id} scope="col" className="p-2">{x.name}</th>)}</tr></thead>
            <tbody className="divide-y">
              {people.map((p) => (
                <tr key={p.employee_id}>
                  <th scope="row" className="p-2 font-normal"><Link className="font-semibold underline" to={`/salaries/${p.employee_id}`}>{p.employee}</Link><br />{p.position}, {p.department}</th>
                  {columns.map((x) => {
                    const cell = p.cells.find((c) => c.training_id === x.id)
                    return (
                      <td key={x.id} className="p-2 align-top">
                        {cell && <Badge tone={SKILL_TONES[cell.state]}>{t(`hr.trainings.states.${cell.state}`)}</Badge>}
                        {cell?.expires_on && <><br />{showDates(cell.expires_on)}</>}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

const useTrainings = () => useHereQuery<Training[]>('hr/trainings')
const useTrainingOptions = () => useHereQuery<TrainingOptions>('hr/training-options')

function Sessions() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const list = useHereQuery<TrainingSession[]>('hr/training-sessions')
  const cancel = useOrgMutation<TrainingSession, TrainingSession>((row) => ({ path: `hr/training-sessions/${row.id}/cancel`, here: true, body: { version: row.version } }))
  const toggle = (key: string) => setOpen(open === key ? '' : key)
  return (
    <section className="space-y-4">
      <CardTitle action={<Button variant="primary" onClick={() => toggle('new')}>{t(open === 'new' ? 'common.cancel' : 'hr.trainings.newSession')}</Button>}>{t('hr.trainings.sessions')}</CardTitle>
      {open === 'new' && <SessionForm onDone={() => setOpen('')} />}
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error ?? cancel.error} />
      {list.data?.length === 0 && open !== 'new' && <p>{t('hr.trainings.noSession')}</p>}
      <ul className="divide-y">
        {list.data?.map((s) => {
          const planned = s.status === 'prevue'
          const name = showDates(`${s.training}, ${s.held_on}`)
          return (
            <li key={s.id} className="space-y-3 py-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p><strong>{s.training}</strong> · {showDates(s.held_on)} <Badge tone={planned ? 'info' : s.status === 'tenue' ? 'good' : 'neutral'}>{t(`hr.trainings.sessionStatuses.${s.status ?? 'prevue'}`)}</Badge></p>
                  <p className="text-sm text-neutral-600">{[s.trainer, s.place, s.cost && amount(s.cost, s.currency ?? '')].filter(Boolean).join(' · ')}</p>
                  <p className="text-sm">{s.people.length === 0 ? t('hr.trainings.noAttendee') : s.people.map((p) => (p.present === false ? t('hr.trainings.absent', { name: p.name }) : p.name)).join(', ')}</p>
                </div>
                {planned && (
                  <span className="flex flex-wrap gap-2">
                    {s.held_on <= isoToday() && s.people.length > 0 && <Button variant="primary" aria-label={t('hr.trainings.holdNamed', { name })} onClick={() => toggle(`hold-${s.id}`)}>{t('hr.trainings.hold')}</Button>}
                    <Button aria-label={t('hr.trainings.editNamed', { name })} onClick={() => toggle(s.id)}>{t(open === s.id ? 'common.cancel' : 'hr.edit')}</Button>
                    <Button aria-label={t('hr.trainings.cancelNamed', { name })} disabled={cancel.isPending} onClick={() => cancel.mutate(s)}>{t('hr.trainings.cancel')}</Button>
                  </span>
                )}
              </div>
              {planned && open === s.id && <SessionForm row={s} onDone={() => setOpen('')} />}
              {planned && open === `hold-${s.id}` && <Attendance row={s} onDone={() => setOpen('')} />}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function SessionForm({ row, onDone }: { row?: TrainingSession; onDone: () => void }) {
  const { t } = useTranslation()
  const trainings = useTrainings()
  const options = useTrainingOptions()
  const [cost, setCost] = useState(row?.cost ?? '')
  const [people, setPeople] = useState<string[]>(row?.people.map((p) => p.employee_id) ?? [])
  const save = useOrgMutation<TrainingSession, Record<string, string>>((v) => ({
    path: row ? `hr/training-sessions/${row.id}` : 'hr/training-sessions', method: row ? 'PUT' : 'POST', here: true,
    body: {
      ...(row ? { version: row.version } : { training_id: v.training_id }), held_on: v.held_on, trainer: v.trainer, place: v.place,
      cost: v.cost ? v.cost.replace(/\s/g, '').replace(',', '.') : null, currency: v.cost ? v.currency : '', employee_ids: people,
    },
  }), onDone)
  if (!options.data || !trainings.data) return <ErrorMessage error={options.error ?? trainings.error} />
  const known = options.data.people
  const rows = [...known, ...(row?.people.filter((p) => !known.some((k) => k.id === p.employee_id)).map((p) => ({ id: p.employee_id, name: p.name, department: '' })) ?? [])]
  const active = trainings.data.filter((x) => x.status === 'actif')
  if (!row && active.length === 0) return <p>{t('hr.trainings.needCatalogue')}</p>
  return (
    <div className="card">
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('hr.save')}>
        {!row && (
          <Select name="training_id" label={t('hr.trainings.training')} defaultValue="" required>
            <option value="" disabled>{t('hr.choose')}</option>
            {active.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
        )}
        <Field name="held_on" type="date" label={t('hr.trainings.heldOn')} defaultValue={row?.held_on} required />
        <Field name="trainer" label={t('hr.trainings.trainer')} defaultValue={row?.trainer} maxLength={150} required />
        <Field name="place" label={t('hr.trainings.place')} defaultValue={row?.place} maxLength={150} />
        <Field name="cost" inputMode="decimal" pattern="[0-9\s]+([.,][0-9]{1,2})?" label={t('hr.trainings.cost')} value={cost} onChange={(e) => setCost(e.target.value)} />
        <Select name="currency" label={t('hr.trainings.currency')} defaultValue={row?.currency ?? ''} required={!!cost.trim()}>
          <option value="">{t('hr.choose')}</option>
          {options.data.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
        </Select>
        <People title={t('hr.trainings.attendees')} rows={rows} chosen={people} onChange={setPeople} />
      </Form>
    </div>
  )
}

function People({ title, rows, chosen, onChange }: { title: string; rows: { id: string; name: string; department?: string }[]; chosen: string[]; onChange: (ids: string[]) => void }) {
  return (
    <fieldset className="col-span-full space-y-2">
      <legend className="text-sm font-medium text-neutral-700">{title}</legend>
      <div className="grid max-h-72 gap-2 overflow-y-auto sm:grid-cols-2">
        {rows.map((p) => <Tick key={p.id} label={[p.name, p.department].filter(Boolean).join(', ')} checked={chosen.includes(p.id)} onChange={(on) => onChange(on ? [...chosen, p.id] : chosen.filter((x) => x !== p.id))} />)}
      </div>
    </fieldset>
  )
}

/** Présences : chaque présent reçoit son certificat. */
function Attendance({ row, onDone }: { row: TrainingSession; onDone: () => void }) {
  const { t } = useTranslation()
  const [present, setPresent] = useState<string[]>([])
  const send = useOrgMutation<TrainingSession>(() => ({ path: `hr/training-sessions/${row.id}/hold`, here: true, body: { version: row.version, present_ids: present } }), onDone)
  return (
    <div className="card space-y-3">
      <p className="text-sm text-neutral-600">{t('hr.trainings.holdHelp')}</p>
      <People title={t('hr.trainings.present')} rows={row.people.map((p) => ({ id: p.employee_id, name: p.name }))} chosen={present} onChange={setPresent} />
      <ErrorMessage error={send.error} />
      <Button variant="primary" disabled={send.isPending} onClick={() => send.mutate(undefined)}>{t('hr.trainings.saveHold', { count: present.length })}</Button>
    </div>
  )
}

function Catalogue() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const [archived, setArchived] = useState(false)
  const list = useTrainings()
  const save = useOrgMutation<Training, { row?: Training; name: string; valid_months: number | null; archived?: boolean }>(({ row, ...body }) => ({
    path: row ? `hr/trainings/${row.id}` : 'hr/trainings', method: row ? 'PUT' : 'POST', here: true, body: { ...body, ...(row && { version: row.version }) },
  }), () => setOpen(''))
  const toggle = (key: string) => { save.reset(); setOpen(open === key ? '' : key) }
  const form = (row?: Training) => (
    <div className="card">
      <Form onSubmit={(v) => save.mutate({ row, name: v.name, valid_months: v.valid_months ? Number(v.valid_months) : null })} pending={save.isPending} error={save.error} submit={t('hr.save')}>
        <Field name="name" label={t('hr.trainings.name')} defaultValue={row?.name} maxLength={120} required />
        <Field name="valid_months" type="number" min={1} max={600} label={t('hr.trainings.validMonths')} defaultValue={row?.valid_months ?? ''} />
      </Form>
    </div>
  )
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => toggle('new')}>{t(open === 'new' ? 'common.cancel' : 'hr.trainings.new')}</Button>}>{t('hr.trainings.catalogue')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.trainings.catalogueHelp')}</p>
      {open === 'new' && form()}
      {!open && <ErrorMessage error={save.error} />}
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && open !== 'new' && <p>{t('hr.trainings.none')}</p>}
      <ul className="divide-y">
        {list.data?.filter((x) => archived || x.status === 'actif').map((x) => (
          <li key={x.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p><strong>{x.name}</strong> {x.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>}</p>
                <p className="text-sm text-neutral-600">{x.valid_months ? t('hr.trainings.validFor', { count: x.valid_months }) : t('hr.trainings.noLimit')}</p>
                {x.requirements.map((r) => <p key={r.target} className="text-sm">{t(`hr.trainings.needs.${r.effect}`, { target: r.target })}</p>)}
              </div>
              <span className="flex flex-wrap gap-2">
                {x.status === 'actif' && <Button aria-label={t('hr.trainings.requireNamed', { name: x.name })} onClick={() => toggle(`need-${x.id}`)}>{t(open === `need-${x.id}` ? 'common.cancel' : 'hr.trainings.require')}</Button>}
                {x.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: x.name })} onClick={() => toggle(x.id)}>{t(open === x.id ? 'common.cancel' : 'hr.edit')}</Button>}
                <Button aria-label={t(x.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: x.name })} disabled={save.isPending}
                  onClick={() => save.mutate({ row: x, name: x.name, valid_months: x.valid_months ?? null, archived: x.status === 'actif' })}>{t(x.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>
              </span>
            </div>
            {open === x.id && form(x)}
            {open === `need-${x.id}` && <Requirements row={x} onDone={() => setOpen('')} />}
          </li>
        ))}
      </ul>
      {list.data?.some((x) => x.status === 'archive') && <Tick label={t('hr.config.showArchived')} checked={archived} onChange={setArchived} />}
    </section>
  )
}

/** Fonctions et services qui exigent cette formation, et l'effet au planning (RG-FOR-01). */
function Requirements({ row, onDone }: { row: Training; onDone: () => void }) {
  const { t } = useTranslation()
  const options = useTrainingOptions()
  const [chosen, setChosen] = useState<Record<string, string>>(Object.fromEntries(row.requirements.map((r) => [r.position_id ?? r.department_id, r.effect])))
  const positions = options.data?.positions ?? []
  // Une fonction archivée ou un service d'un autre établissement garde son exigence.
  const others = row.requirements.filter((r) => !positions.some((p) => p.id === r.position_id) && !options.data?.departments.some((d) => d.id === r.department_id))
  const save = useOrgMutation<Training>(() => ({
    path: `hr/trainings/${row.id}/requirements`, method: 'PUT', here: true,
    body: {
      version: row.version,
      requirements: [
        ...others.map(({ position_id, department_id, effect }) => ({ position_id, department_id, effect })),
        ...positions.filter((p) => chosen[p.id]).map((p) => ({ position_id: p.id, effect: chosen[p.id] })),
        ...(options.data?.departments.filter((d) => chosen[d.id]).map((d) => ({ department_id: d.id, effect: chosen[d.id] })) ?? []),
      ],
    },
  }), onDone)
  if (!options.data) return <ErrorMessage error={options.error} />
  const block = (title: string, rows: { id: string; name: string }[]) => rows.length > 0 && (
    <fieldset className="space-y-3">
      <legend className="mb-2 font-semibold">{title}</legend>
      <div className="form-grid">
        {rows.map((r) => (
          <Select key={r.id} label={r.name} value={chosen[r.id] ?? ''} onChange={(e) => setChosen({ ...chosen, [r.id]: e.target.value })}>
            <option value="">{t('hr.trainings.effects.none')}</option>
            <option value="alerte">{t('hr.trainings.effects.alerte')}</option>
            <option value="blocage">{t('hr.trainings.effects.blocage')}</option>
          </Select>
        ))}
      </div>
    </fieldset>
  )
  return (
    <div className="card space-y-5">
      <p className="text-sm text-neutral-600">{t('hr.trainings.requireHelp')}</p>
      {block(t('hr.config.positions'), positions)}
      {block(t('hr.config.departments'), options.data.departments)}
      <ErrorMessage error={save.error} />
      <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate(undefined)}>{t('hr.save')}</Button>
    </div>
  )
}

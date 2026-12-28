import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { AbsenceTypes, Holidays } from './AbsenceConfig'
import { ClockTerminals } from './ClockConfig'
import { JourneyStepsConfig } from './JourneyConfig'
import type { Department, Option, Position } from './model'
import { PayrollCodes, PayrollRubrics } from './PayrollConfig'
import { HrPage } from './shared'
import { SocialRules, Templates } from './SocialConfig'
import { StaffingRulesConfig } from './Staffing'

/** E232 : services de l'établissement et fonctions de l'organisation. */
export function HrConfigPage() {
  const { t } = useTranslation()
  return (
    <HrPage title={t('menu.hr.config')} subtitle={t('hr.config.help')}>
      <Departments />
      <Positions />
      <ClockTerminals />
      <SocialRules />
      <AbsenceTypes />
      <Holidays />
      <PayrollRubrics />
      <PayrollCodes />
      <StaffingRulesConfig />
      <JourneyStepsConfig />
      <Templates />
    </HrPage>
  )
}

type Row = { id: string; name: string; status?: 'actif' | 'archive'; version?: number }

/** Liste nommée : créer, modifier, archiver. Seuls la ligne et le formulaire changent. */
function Named<T extends Row>({ path, title, help, add, empty, describe, fields }: {
  path: string; title: string; help: string; add: string; empty: string; describe: (row: T) => ReactNode; fields: (row?: T) => ReactNode
}) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const [archived, setArchived] = useState(false)
  const list = useHereQuery<T[]>(path)
  const save = useOrgMutation<T, Record<string, unknown>>((body) => ({ path: body.id ? `${path}/${body.id}` : path, method: body.id ? 'PATCH' : 'POST', here: true, body }), () => setEditing(''))
  const archive = useOrgMutation<T, T>((row) => ({ path: `${path}/${row.id}/archive`, here: true, body: { version: row.version, archived: row.status === 'actif' } }))
  const toggle = (id: string) => { save.reset(); setEditing(editing === id ? '' : id) }
  const form = (row?: T) => (
    <Form onSubmit={(v) => save.mutate({ ...v, ...('manager_id' in v && { manager_id: v.manager_id || null }), ...(row && { id: row.id, version: row.version }) })} pending={save.isPending} error={save.error} submit={t('hr.save')}>
      <Field name="name" label={t('hr.config.name')} defaultValue={row?.name} maxLength={80} required />
      {fields(row)}
    </Form>
  )
  const rows = list.data?.filter((r) => archived || r.status === 'actif')
  return (
    <section className="space-y-4">
      <CardTitle action={list.data && <Button variant="primary" onClick={() => toggle('new')}>{t(editing === 'new' ? 'common.cancel' : add)}</Button>}>{title}</CardTitle>
      <p className="text-sm text-neutral-600">{help}</p>
      {editing === 'new' && <div className="card">{form()}</div>}
      <ErrorMessage error={list.error ?? archive.error} />
      {list.isPending && <Loading />}
      {rows?.length === 0 && editing !== 'new' && <p>{empty}</p>}
      <ul className="divide-y">
        {rows?.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div><p><strong>{row.name}</strong> {row.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>}</p>{describe(row)}</div>
              <span className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: row.name })} onClick={() => toggle(row.id)}>{t(editing === row.id ? 'common.cancel' : 'hr.edit')}</Button>}
                <Button aria-label={t(row.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: row.name })} disabled={archive.isPending} onClick={() => archive.mutate(row)}>{t(row.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>
              </span>
            </div>
            {editing === row.id && <div className="card">{form(row)}</div>}
          </li>
        ))}
      </ul>
      {list.data?.some((r) => r.status === 'archive') && <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('hr.config.showArchived')}</label>}
    </section>
  )
}

function Departments() {
  const { t } = useTranslation()
  const managers = useHereQuery<Option[]>('hr/managers')
  return (
    <Named<Department> path="hr/departments" title={t('hr.config.departments')} help={t('hr.config.departmentsHelp')} add="hr.config.newDepartment" empty={t('hr.config.noDepartment')}
      describe={(row) => (
        <p className="text-sm text-neutral-600">{row.manager ? t('hr.config.managedBy', { name: row.manager }) : t('hr.config.noManager')} {row.manager && !row.manager_has_account && <Badge tone="warning">{t('hr.config.managerWithoutAccount')}</Badge>}</p>
      )}
      fields={(row) => {
        const known = managers.data ?? []
        // Le chef parti de l'établissement reste affiché tant qu'on ne le remplace pas.
        const list = row?.manager_id && !known.some((m) => m.id === row.manager_id) ? [{ id: row.manager_id, name: row.manager }, ...known] : known
        return (
          <Select key={list.length} name="manager_id" label={t('hr.config.manager')} defaultValue={row?.manager_id ?? ''}>
            <option value="">{t('hr.config.noManager')}</option>
            {list.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </Select>
        )
      }} />
  )
}

function Positions() {
  const { t } = useTranslation()
  return (
    <Named<Position> path="hr/positions" title={t('hr.config.positions')} help={t('hr.config.positionsHelp')} add="hr.config.newPosition" empty={t('hr.config.noPosition')}
      describe={(row) => row.category && <p className="text-sm text-neutral-600">{row.category}</p>}
      fields={(row) => <Field name="category" label={t('hr.config.category')} defaultValue={row?.category} maxLength={60} />} />
  )
}

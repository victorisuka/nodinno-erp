import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { SECTIONS, useDepartments, type Department } from './model'
import { LedgerFrame } from './shared'

/** Services : l'axe exigé sur chaque charge et chaque produit (Comptabilité, 11.1). */
export function DepartmentsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const rows = useDepartments()
  const [added, setAdded] = useState(0)
  const add = useOrgMutation<Department[], Record<string, string>>((body) => ({ path: 'accounting/departments', here: true, body }), () => setAdded(added + 1))
  const fill = useOrgMutation<Department[]>(() => ({ path: 'accounting/departments/defaults', here: true }))
  const may = canHere('journal.manage')
  return (
    <LedgerFrame title={t('menu.accounting.departments')} help={t('accounting.department.help')} loading={!!establishmentId && rows.isPending} error={rows.error}
      actions={may && rows.data && rows.data.length < 9 && <Button disabled={fill.isPending} onClick={() => fill.mutate(undefined)}>{t('accounting.department.defaults')}</Button>}>
      {() => (
        <>
          <ErrorMessage error={fill.error} />
          {rows.data?.length === 0 && <p>{t('accounting.department.none')}</p>}
          <ul className="divide-y">{rows.data?.map((row) => <Line key={row.id} row={row} />)}</ul>
          {may && (
            <section key={added}>
              <Form pending={add.isPending} error={add.error} submit={t('accounting.department.add')} onSubmit={add.mutate}>
                <Field name="code" label={t('accounting.department.code')} pattern="[A-Za-z0-9]{1,10}" maxLength={10} required />
                <Field name="label" label={t('accounting.department.label')} maxLength={100} required />
                <SectionField />
              </Form>
            </section>
          )}
        </>
      )}
    </LedgerFrame>
  )
}

/** Où le service se place dans le résultat de l'hôtel (11.2). */
function SectionField({ value = '' }: { value?: string }) {
  const { t } = useTranslation()
  return (
    <Select name="section" label={t('accounting.department.section')} defaultValue={value} required>
      <option value="" />
      {SECTIONS.map((s) => <option key={s} value={s}>{t(`accounting.department.sections.${s}`)}</option>)}
    </Select>
  )
}

function Line({ row }: { row: Department }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const save = useOrgMutation<Department[], Record<string, unknown>>((body) => ({ path: `accounting/departments/${row.id}`, method: 'PATCH', here: true, body: { version: row.version, ...body } }), () => setEditing(false))
  const live = row.status === 'actif'
  return (
    <li className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex flex-wrap items-center gap-2"><strong>{row.code}</strong> <span>{row.label}</span> {live && <Badge tone={row.section ? 'neutral' : 'warning'}>{t(`accounting.department.sections.${row.section || 'a_classer'}`)}</Badge>} {!live && <Badge>{t('accounting.journal.archived')}</Badge>}</p>
        {canHere('journal.manage') && (
          <div className="flex gap-2">
            {live && <Button aria-label={t('accounting.party.editNamed', { name: row.label })} onClick={() => setEditing(!editing)}>{t('accounting.edit')}</Button>}
            <Button disabled={save.isPending} aria-label={t(live ? 'accounting.party.archiveNamed' : 'accounting.party.restoreNamed', { name: row.label })} onClick={() => save.mutate({ status: live ? 'archive' : 'actif' })}>{t(live ? 'accounting.journal.archive' : 'accounting.journal.restore')}</Button>
          </div>
        )}
      </div>
      {editing
        ? <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={(v) => save.mutate(v)}><Field name="label" label={t('accounting.department.label')} defaultValue={row.label} maxLength={100} required /><SectionField value={row.section} /></Form>
        : <ErrorMessage error={save.error} />}
    </li>
  )
}

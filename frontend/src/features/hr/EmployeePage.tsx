import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { ApiError } from '@/api/client'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { FileButton, Picture } from '@/features/maintenance/shared'
import { BankSection } from './BankSection'
import { ClockCodeSection } from './ClockConfig'
import { ContractsSection, DocumentsSection } from './FileSections'
import { CertificatesSection, ItemsSection, JourneySection } from './JourneySections'
import { PrivateSection } from './PrivateSection'
import { fullName, isoToday, phase, useOptions, type Account, type Assignment, type Employee } from './model'
import { DepartmentSelect, HrPage, Period } from './shared'

/** E217 : dossier d'un salarié. Chaque bloc suit sa propre permission ; le serveur la revérifie. */
export function EmployeePage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const file = useHereQuery<Employee>(`hr/employees/${id}`)
  const row = file.data
  const open = row?.status === 'actif'
  const editable = open && canHere('employee.edit')
  return (
    <HrPage title={row ? fullName(row) : t('hr.employee')} subtitle={row && t('hr.numberOf', { number: row.number })} back="/salaries" loading={file.isPending} error={file.error}>
      {row && (
        <>
          {!open && <p className="rounded border border-neutral-300 bg-neutral-50 p-3">{t('hr.archivedNote')}</p>}
          <Identity row={row} editable={editable} />
          <Jobs row={row} editable={editable} />
          {canHere('employment_contract.view') && <ContractsSection employeeId={row.id} editable={open} />}
          <DocumentsSection employeeId={row.id} editable={open} />
          {canHere('training.view') && <CertificatesSection employeeId={row.id} editable={open} />}
          {canHere('issued_item.manage') && <ItemsSection employeeId={row.id} editable={open} />}
          <JourneySection employee={row} />
          {canHere('employee.view_private') && <PrivateSection employee={row} editable={editable} />}
          {(['view_bank', 'edit_bank', 'approve_bank'] as const).some((x) => canHere(`employee.${x}`)) && <BankSection employee={row} editable={open} />}
          {row.whole && canHere('employee.edit') && <AccountSection row={row} editable={editable} />}
          {canHere('employee.edit') && <ClockCodeSection employeeId={row.id} editable={editable} />}
          {canHere('employee.edit') && <ArchiveSection row={row} />}
        </>
      )}
    </HrPage>
  )
}

function Identity({ row, editable }: { row: Employee; editable: boolean }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const path = `hr/employees/${row.id}`
  const save = useOrgMutation<Employee, Record<string, string>>((body) => ({ path, method: 'PATCH', here: true, body: { ...body, version: row.version } }), () => setEditing(false))
  const dropPhoto = useOrgMutation(() => ({ path: `${path}/photo`, method: 'DELETE', here: true }))
  return (
    <section>
      <CardTitle action={editable && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'hr.edit')}</Button>}>{t('hr.identity')}</CardTitle>
      <div className="flex flex-wrap gap-5">
        {row.has_photo && <Picture key={row.version} path={`${path}/photo`} alt={t('hr.photoOf', { name: fullName(row) })} className="size-28 rounded object-cover" />}
        {editing ? (
          <div className="min-w-0 flex-1 space-y-5">
            <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('hr.save')}>
              <Field name="first_name" label={t('hr.firstName')} defaultValue={row.first_name} maxLength={150} required />
              <Field name="last_name" label={t('hr.lastName')} defaultValue={row.last_name} maxLength={150} required />
              <Field name="phone" type="tel" label={t('hr.phoneOptional')} defaultValue={row.phone} maxLength={30} />
            </Form>
            <FileButton path={`${path}/photo`} label={t(row.has_photo ? 'hr.changePhoto' : 'hr.addPhoto')} />
            {row.has_photo && <Button disabled={dropPhoto.isPending} onClick={() => dropPhoto.mutate(undefined)}>{t('hr.dropPhoto')}</Button>}
            <ErrorMessage error={dropPhoto.error} />
          </div>
        ) : (
          <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
            <div><dt className="text-sm text-neutral-600">{t('hr.phone')}</dt><dd>{row.phone ? <a className="underline" href={`tel:${row.phone}`}>{row.phone}</a> : t('hr.none')}</dd></div>
            <div><dt className="text-sm text-neutral-600">{t('hr.position')}</dt><dd>{row.place?.position ?? t('hr.none')}</dd></div>
            <div><dt className="text-sm text-neutral-600">{t('hr.department')}</dt><dd>{row.place ? `${row.place.department} · ${row.place.establishment}` : t('hr.none')}</dd></div>
          </dl>
        )}
      </div>
    </section>
  )
}

/** Affectations : où la personne travaille, et depuis quand. */
function Jobs({ row, editable }: { row: Employee; editable: boolean }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const options = useOptions()
  const mayEdit = (a: Assignment) => editable && !!options.data?.departments.some((d) => d.id === a.department_id)
  return (
    <section className="space-y-3">
      <CardTitle action={editable && <Button onClick={() => setEditing(editing === 'new' ? '' : 'new')}>{t(editing === 'new' ? 'common.cancel' : 'hr.addAssignment')}</Button>}>{t('hr.assignments')}</CardTitle>
      {editing === 'new' && <NewAssignment row={row} onDone={() => setEditing('')} />}
      <ul className="divide-y">
        {row.assignments.map((a) => (
          <li key={a.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="space-y-1">
                <p><strong>{a.position}</strong> · {a.department} · {a.establishment} {!a.is_main && <Badge>{t('hr.secondary')}</Badge>} {a.seconded && <Badge tone="info">{t('hr.seconded')}</Badge>}</p>
                <Period place={a} />
              </div>
              {mayEdit(a) && <Button aria-label={t('hr.editAssignment', { name: `${a.position}, ${a.department}` })} onClick={() => setEditing(editing === a.id ? '' : a.id)}>{t(editing === a.id ? 'common.cancel' : 'hr.edit')}</Button>}
            </div>
            {editing === a.id && <EditAssignment row={a} only={row.assignments.length === 1} onDone={() => setEditing('')} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function NewAssignment({ row, onDone }: { row: Employee; onDone: () => void }) {
  const { t } = useTranslation()
  const options = useOptions()
  const [main, setMain] = useState(true)
  const save = useOrgMutation<Employee, Record<string, string>>((v) => ({
    path: `hr/employees/${row.id}/assignments`, here: true,
    body: { department_id: v.department_id, position_id: v.position_id, starts_on: v.starts_on, ends_on: v.ends_on || null, is_main: main, seconded: v.seconded === 'on' },
  }), onDone)
  // Le serveur dit quand l'établissement relève d'une autre société que l'employeur (RG-CTR-06).
  const outside = save.error instanceof ApiError && save.error.code === 'AFFECTATION_HORS_ENTITE'
  const endless = row.assignments.some((a) => a.is_main && !a.ends_on)
  if (!options.data) return <ErrorMessage error={options.error} />
  return (
    <div className="card space-y-4">
      <label className="flex gap-2"><input type="checkbox" checked={main} onChange={(e) => setMain(e.target.checked)} /> {t('hr.isMain')}</label>
      <p className="text-sm text-neutral-600">{t(main && endless ? 'hr.mainReplaces' : main ? 'hr.mainHelp' : 'hr.secondaryHelp')}</p>
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('hr.saveAssignment')}>
        <DepartmentSelect name="department_id" label={t('hr.department')} options={options.data} required defaultValue=""><option value="" disabled>{t('hr.choose')}</option></DepartmentSelect>
        <PositionSelect />
        <Field name="starts_on" type="date" label={t('hr.startsOn')} defaultValue={isoToday()} required />
        <Field name="ends_on" type="date" label={t('hr.endsOnOptional')} />
        {outside && <label className="flex gap-2"><input type="checkbox" name="seconded" /> {t('hr.isSeconded')}</label>}
      </Form>
    </div>
  )
}

function PositionSelect({ current }: { current?: Assignment }) {
  const { t } = useTranslation()
  const known = useOptions().data?.positions ?? []
  // Une fonction archivée depuis reste celle de l'affectation.
  const list = current && !known.some((p) => p.id === current.position_id) ? [{ id: current.position_id, name: current.position }, ...known] : known
  return (
    <Select name="position_id" label={t('hr.position')} required defaultValue={current?.position_id ?? ''}>
      <option value="" disabled>{t('hr.choose')}</option>
      {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </Select>
  )
}

function EditAssignment({ row, only, onDone }: { row: Assignment; only: boolean; onDone: () => void }) {
  const { t } = useTranslation()
  const [removing, setRemoving] = useState(false)
  const path = `hr/assignments/${row.id}`
  const save = useOrgMutation<Employee, Record<string, string>>((v) => ({
    path, method: 'PATCH', here: true,
    body: { version: row.version, position_id: v.position_id, starts_on: v.starts_on, ends_on: v.ends_on || null, is_main: v.is_main === 'on' },
  }), onDone)
  const remove = useOrgMutation(() => ({ path: `${path}?version=${row.version}`, method: 'DELETE', here: true }), onDone)
  return (
    <div className="card space-y-4">
      <p className="text-sm text-neutral-600">{t('hr.editAssignmentHelp')}</p>
      <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('hr.saveAssignment')}>
        <PositionSelect current={row} />
        <Field name="starts_on" type="date" label={t('hr.startsOn')} defaultValue={row.starts_on} required />
        <Field name="ends_on" type="date" label={t('hr.endsOnOptional')} defaultValue={row.ends_on ?? ''} />
        <label className="flex gap-2"><input type="checkbox" name="is_main" defaultChecked={row.is_main} /> {t('hr.isMain')}</label>
      </Form>
      {!only && !removing && <Button onClick={() => setRemoving(true)}>{t('hr.removeAssignment')}</Button>}
      {removing && (
        <div className="space-y-3 border-t pt-3">
          <p>{t('hr.removeAssignmentConfirm')}</p>
          <div className="flex gap-2">
            <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(undefined)}>{t('hr.removeAssignment')}</Button>
            <Button onClick={() => setRemoving(false)}>{t('common.back')}</Button>
          </div>
        </div>
      )}
      <ErrorMessage error={remove.error} />
    </div>
  )
}

/** Compte de la personne dans l'ERP : lié ou invité. Aucun rôle ne vient d'ici (EF-HR-02). */
function AccountSection({ row, editable }: { row: Employee; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [linking, setLinking] = useState(false)
  const free = useHereQuery<Account[]>('hr/accounts', linking)
  const link = useOrgMutation<Employee, string | null>((membership_id) => ({ path: `hr/employees/${row.id}/account`, method: 'PUT', here: true, body: { version: row.version, membership_id } }), () => setLinking(false))
  const invite = useOrgMutation<Employee, Record<string, string>>((v) => ({ path: `hr/employees/${row.id}/invitation`, here: true, body: { version: row.version, email: v.email } }), () => setLinking(false))
  return (
    <section className="space-y-3">
      <CardTitle action={editable && !row.account && <Button onClick={() => setLinking(!linking)}>{t(linking ? 'common.cancel' : 'hr.account.give')}</Button>}>{t('hr.account.title')}</CardTitle>
      {row.account ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p>{row.account.name} · {row.account.login} <Badge tone={row.account.status === 'active' ? 'good' : 'warning'}>{t(`status.${row.account.status}`)}</Badge></p>
          {editable && <Button disabled={link.isPending} onClick={() => link.mutate(null)}>{t('hr.account.unlink')}</Button>}
        </div>
      ) : <p>{t('hr.account.none')}</p>}
      {row.account && <p className="text-sm text-neutral-600">{t('hr.account.help')}</p>}
      {linking && !row.account && (
        <div className="card space-y-5">
          {free.data && free.data.length > 0 && (
            <Form onSubmit={(v) => link.mutate(v.membership_id)} pending={link.isPending} error={link.error} submit={t('hr.account.link')}>
              <Select name="membership_id" label={t('hr.account.existing')} required defaultValue="">
                <option value="" disabled>{t('hr.choose')}</option>
                {free.data.map((a) => <option key={a.id} value={a.id}>{[a.name, a.login].filter(Boolean).join(' · ')}</option>)}
              </Select>
            </Form>
          )}
          {free.data?.length === 0 && <p>{t('hr.account.noneFree')}</p>}
          <ErrorMessage error={free.error} />
          {canHere('user.create') && (
            <Form onSubmit={invite.mutate} pending={invite.isPending} error={invite.error} submit={t('hr.account.invite')}>
              <Field name="email" type="email" label={t('hr.account.email')} required />
            </Form>
          )}
          <p className="text-sm text-neutral-600">{t('hr.account.noRole')}</p>
        </div>
      )}
      {!linking && <ErrorMessage error={link.error} />}
    </section>
  )
}

/** On archive, on n'efface pas : le matricule et l'historique restent (RG-SAL-03, RG-SAL-04). */
function ArchiveSection({ row }: { row: Employee }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const archived = row.status === 'archive'
  const send = useOrgMutation<Employee>(() => ({ path: `hr/employees/${row.id}/archive`, here: true, body: { version: row.version, archived: !archived } }), () => setAsking(false))
  const working = row.assignments.some((a) => phase(a) !== 'ended')
  if (!archived && working) return null
  return (
    <section className="space-y-3">
      {archived || asking ? (
        <>
          {!archived && <p>{t('hr.archiveConfirm')}</p>}
          <div className="flex gap-2">
            <Button variant={archived ? 'primary' : 'danger'} disabled={send.isPending} onClick={() => send.mutate(undefined)}>{t(archived ? 'hr.reactivate' : 'hr.archive')}</Button>
            {!archived && <Button onClick={() => setAsking(false)}>{t('common.back')}</Button>}
          </div>
        </>
      ) : <Button onClick={() => setAsking(true)}>{t('hr.archive')}</Button>}
      <ErrorMessage error={send.error} />
    </section>
  )
}

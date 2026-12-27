import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { ApiError } from '@/api/client'
import { Badge, Button, Field, Form } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { isoToday, useOptions, type Candidate, type Employee } from './model'
import { DepartmentSelect, HrPage } from './shared'

/** Un dossier naît avec sa première affectation ; un homonyme est montré avant de créer (RG-SAL-01). */
export function NewEmployeePage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const options = useOptions()
  const [body, setBody] = useState<Record<string, unknown> | null>(null)
  const create = useOrgMutation<Employee, Record<string, unknown>>((values) => ({ path: 'hr/employees', here: true, body: values }), (made) => navigate(`/salaries/${made.id}`))
  const twins = create.error instanceof ApiError && create.error.code === 'DOUBLON_PROBABLE' ? (create.error.data.candidates as Candidate[]) : []
  function submit(v: Record<string, string>) {
    const values = {
      first_name: v.first_name, last_name: v.last_name, number: v.number, phone: v.phone, birth_date: v.birth_date || null,
      assignment: { department_id: v.department_id, position_id: v.position_id, starts_on: v.starts_on, ends_on: v.ends_on || null },
    }
    setBody(values)
    create.mutate(values)
  }
  return (
    <HrPage title={t('hr.newEmployee')} back="/salaries" loading={options.isPending} error={options.error}>
      {twins.length > 0 && (
        <div role="alert" className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{t('hr.duplicate')}</p>
          <ul>
            {twins.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-2">
                {c.visible ? <Link className="underline" to={`/salaries/${c.id}`}>{c.name} ({c.number})</Link> : <span>{c.name} ({c.number}) — {t('hr.elsewhere')}</span>}
                {c.archived && <Badge>{t('hr.archived')}</Badge>}
                <span className="text-sm">{t(c.same_birth_date ? 'hr.sameBirthDate' : 'hr.sameName')}</span>
              </li>
            ))}
          </ul>
          <Button disabled={create.isPending} onClick={() => create.mutate({ ...body, force: true })}>{t('hr.createAnyway')}</Button>
        </div>
      )}
      {options.data && (
        <section className="card">
          <Form onSubmit={submit} pending={create.isPending} error={twins.length ? null : create.error} submit={t('hr.create')}>
            <Field name="first_name" label={t('hr.firstName')} maxLength={150} required />
            <Field name="last_name" label={t('hr.lastName')} maxLength={150} required />
            <Field name="birth_date" type="date" max={isoToday()} label={t('hr.birthDateOptional')} />
            <Field name="phone" type="tel" label={t('hr.phoneOptional')} maxLength={30} />
            <Field name="number" label={t('hr.numberOptional')} placeholder={t('hr.numberHint')} maxLength={30} />
            <DepartmentSelect name="department_id" label={t('hr.department')} options={options.data} required defaultValue=""><option value="" disabled>{t('hr.choose')}</option></DepartmentSelect>
            <Select name="position_id" label={t('hr.position')} required defaultValue="">
              <option value="" disabled>{t('hr.choose')}</option>
              {options.data.positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            <Field name="starts_on" type="date" label={t('hr.startsOn')} defaultValue={isoToday()} required />
            <Field name="ends_on" type="date" label={t('hr.endsOnOptional')} />
          </Form>
          <p className="mt-4 text-sm text-neutral-600">{t('hr.numberNote')}</p>
        </section>
      )}
    </HrPage>
  )
}

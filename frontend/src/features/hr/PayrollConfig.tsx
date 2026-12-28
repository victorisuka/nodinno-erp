import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { RUBRIC_KINDS, type PayrollCodes as Codes, type PayrollRubric } from './model'

/** Rubriques de primes et retenues : l'ERP n'en propose aucune. */
export function PayrollRubrics() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const list = useHereQuery<PayrollRubric[]>('hr/payroll-rubrics')
  const save = useOrgMutation<PayrollRubric, Record<string, unknown>>(({ id, ...body }) => ({ path: id ? `hr/payroll-rubrics/${id}` : 'hr/payroll-rubrics', method: id ? 'PATCH' : 'POST', here: true, body }), () => setEditing(''))
  const toggle = (id: string) => { save.reset(); setEditing(editing === id ? '' : id) }
  return (
    <section className="space-y-4">
      <CardTitle action={list.data && <Button variant="primary" onClick={() => toggle('new')}>{t(editing === 'new' ? 'common.cancel' : 'hr.payCodes.newRubric')}</Button>}>{t('hr.payCodes.rubrics')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.payCodes.rubricsHelp')}</p>
      {editing === 'new' && (
        <div className="card">
          <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={save.mutate}>
            <Field name="name" label={t('hr.config.name')} maxLength={80} required />
            <Select name="kind" label={t('hr.payCodes.kind')}>{RUBRIC_KINDS.map((k) => <option key={k} value={k}>{t(`hr.payItems.kinds.${k}`)}</option>)}</Select>
          </Form>
        </div>
      )}
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error ?? (editing ? null : save.error)} />
      {list.data?.length === 0 && editing !== 'new' && <p>{t('hr.payCodes.noRubric')}</p>}
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p><strong>{row.name}</strong> · {t(`hr.payItems.kinds.${row.kind}`)} {row.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>}</p>
              <span className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: row.name })} onClick={() => toggle(row.id)}>{t(editing === row.id ? 'common.cancel' : 'hr.edit')}</Button>}
                <Button disabled={save.isPending} aria-label={t(row.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: row.name })} onClick={() => save.mutate({ id: row.id, version: row.version, name: row.name, archived: row.status === 'actif' })}>{t(row.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>
              </span>
            </div>
            {editing === row.id && <div className="card"><Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={(v) => save.mutate({ ...v, id: row.id, version: row.version })}><Field name="name" label={t('hr.config.name')} defaultValue={row.name} maxLength={80} required /></Form></div>}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Codes du logiciel de paie de la société ; sans code, l'export garde le nom de l'élément. */
export function PayrollCodes() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const found = useHereQuery<Codes>('hr/payroll-codes')
  const save = useOrgMutation<Codes, Record<string, string>>((v) => ({ path: 'hr/payroll-codes', method: 'PUT', here: true, body: { codes: Object.entries(v).map(([element, code]) => ({ element, code })) } }), () => setEditing(false))
  const rows = found.data?.codes ?? []
  const families = [...new Set(rows.map((r) => r.family))]
  const set = rows.filter((r) => r.code).length
  return (
    <section className="space-y-4">
      <CardTitle action={found.data && <Button onClick={() => { save.reset(); setEditing(!editing) }}>{t(editing ? 'common.cancel' : 'hr.payCodes.edit')}</Button>}>{t('hr.payCodes.codes')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.payCodes.codesHelp')}</p>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {found.data && !editing && <p>{t('hr.payCodes.filled', { entity: found.data.legal_entity, count: set, total: rows.length })}</p>}
      {editing && (
        <Form submit={t('hr.save')} pending={save.isPending} error={save.error} onSubmit={save.mutate}>
          {families.map((family) => (
            <fieldset key={family} className="space-y-3">
              <legend className="font-medium">{t(`hr.payCodes.families.${family}`)}</legend>
              {rows.filter((r) => r.family === family).map((r) => <Field key={r.element} name={r.element} label={r.label} defaultValue={r.code} maxLength={40} />)}
            </fieldset>
          ))}
        </Form>
      )}
    </section>
  )
}

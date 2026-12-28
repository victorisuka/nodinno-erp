import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { PAYS, type AbsenceSettings, type AbsenceType } from './model'

const useSettings = () => useHereQuery<AbsenceSettings>('hr/absence-types')

/** Types d'absence : ceux de l'ERP gardent leur nom ; le client précise la paie et en ajoute. */
export function AbsenceTypes() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const found = useSettings()
  const save = useOrgMutation<AbsenceType, Record<string, unknown>>((body) => ({ path: body.id ? `hr/absence-types/${body.id}` : 'hr/absence-types', method: body.id ? 'PATCH' : 'POST', here: true, body }), () => setEditing(''))
  const toggle = (id: string) => { save.reset(); setEditing(editing === id ? '' : id) }
  const form = (row?: AbsenceType) => (
    <Form submit={t('hr.save')} pending={save.isPending} error={save.error}
      onSubmit={(v) => save.mutate({ name: v.name ?? row?.name, pay: v.pay, max_days: v.max_days ? Number(v.max_days) : null, ...(row ? { id: row.id, version: row.version } : { family: v.family === 'on' }) })}>
      {!row?.built_in && <Field name="name" label={t('hr.config.name')} defaultValue={row?.name} maxLength={60} required />}
      <Select name="pay" label={t('hr.leave.pay')} defaultValue={row?.pay ?? 'a_preciser'}>
        {PAYS.map((p) => <option key={p} value={p}>{t(`hr.leave.pays.${p}`)}</option>)}
      </Select>
      <Field name="max_days" type="number" min={1} max={365} label={t('hr.leave.maxDays')} defaultValue={row?.max_days ?? ''} />
      {!row && <label className="flex gap-2"><input type="checkbox" name="family" /> {t('hr.leave.family')}</label>}
    </Form>
  )
  return (
    <section className="space-y-4">
      <CardTitle action={found.data && <Button variant="primary" onClick={() => toggle('new')}>{t(editing === 'new' ? 'common.cancel' : 'hr.leave.newType')}</Button>}>{t('hr.leave.types')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.leave.typesHelp')}</p>
      {editing === 'new' && <div className="card">{form()}</div>}
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error ?? (editing ? null : save.error)} />
      <ul className="divide-y">
        {found.data?.types.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p><strong>{row.name}</strong> {row.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>} {row.pay === 'a_preciser' && <Badge tone="warning">{t('hr.leave.payUnset')}</Badge>}</p>
                <p className="text-sm text-neutral-600">{[row.pay !== 'a_preciser' && t(`hr.leave.pays.${row.pay}`), row.max_days && t('hr.leave.perEvent', { count: row.max_days }), row.discreet && t('hr.leave.discreet')].filter(Boolean).join(' · ')}</p>
              </div>
              <span className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: row.name })} onClick={() => toggle(row.id)}>{t(editing === row.id ? 'common.cancel' : 'hr.edit')}</Button>}
                {!row.built_in && <Button aria-label={t(row.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: row.name })} disabled={save.isPending} onClick={() => save.mutate({ id: row.id, version: row.version, name: row.name, archived: row.status === 'actif' })}>{t(row.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>}
              </span>
            </div>
            {editing === row.id && <div className="card">{form(row)}</div>}
          </li>
        ))}
      </ul>
      {!!found.data?.proposals.length && (
        <div className="space-y-2">
          <h3 className="font-semibold">{t('hr.leave.proposals')}</h3>
          <p className="text-sm text-neutral-600">{t('hr.leave.proposalsHelp', { source: found.data.proposals[0].source })}</p>
          <ul className="divide-y">
            {found.data.proposals.map((p) => (
              <li key={p.name} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>{p.name} · {t('hr.leave.perEvent', { count: p.max_days })}</span>
                <Button aria-label={t('hr.leave.createNamed', { name: p.name })} disabled={save.isPending} onClick={() => save.mutate({ name: p.name, max_days: p.max_days, family: true })}>{t('hr.leave.createType')}</Button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

/** Jours fériés : l'ERP n'en connaît aucun ; ils ne se décomptent pas d'un congé. */
export function Holidays() {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const found = useSettings()
  const add = useOrgMutation<unknown, Record<string, string>>((v) => ({ path: 'hr/holidays', here: true, body: { day: v.day, name: v.name, here: v.here === 'on' } }), () => setAdding(false))
  const drop = useOrgMutation<void, string>((id) => ({ path: `hr/holidays/${id}`, method: 'DELETE', here: true }))
  return (
    <section className="space-y-4">
      <CardTitle action={<Button variant="primary" onClick={() => { add.reset(); setAdding(!adding) }}>{t(adding ? 'common.cancel' : 'hr.leave.newHoliday')}</Button>}>{t('hr.leave.holidaysTitle')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.leave.holidaysHelp')}</p>
      {adding && (
        <div className="card">
          <Form submit={t('hr.save')} pending={add.isPending} error={add.error} onSubmit={(v) => add.mutate(v)}>
            <Field name="day" type="date" label={t('hr.leave.on')} required />
            <Field name="name" label={t('hr.config.name')} maxLength={80} required />
            <label className="flex gap-2"><input type="checkbox" name="here" /> {t('hr.leave.holidayHere')}</label>
          </Form>
        </div>
      )}
      <ErrorMessage error={drop.error} />
      {found.data?.holidays.length === 0 && <p>{t('hr.leave.noHoliday')}</p>}
      <ul className="divide-y">
        {found.data?.holidays.map((h) => (
          <li key={h.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span><strong>{showDates(h.day)}</strong> · {h.name}{h.establishment_id && ` · ${t('hr.leave.holidayHere')}`}</span>
            <Button aria-label={t('hr.leave.removeNamed', { name: h.name })} disabled={drop.isPending} onClick={() => drop.mutate(h.id)}>{t('hr.leave.remove')}</Button>
          </li>
        ))}
      </ul>
    </section>
  )
}

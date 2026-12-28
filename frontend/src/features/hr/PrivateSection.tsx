import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { isoToday, type Employee, type PrivateData } from './model'

const TEXTS = ['address', 'nationality', 'document_type', 'document_number', 'social_number', 'emergency_name', 'emergency_relation', 'emergency_phone'] as const
const LIMITS: Record<(typeof TEXTS)[number], number> = {
  address: 300, nationality: 60, document_type: 60, document_number: 60, social_number: 60, emergency_name: 120, emergency_relation: 60, emergency_phone: 30,
}

/**
 * Masquées par défaut : les afficher est un geste, journalisé. La réponse ne va donc pas dans le
 * cache des lectures, qui la redemanderait toute seule.
 */
export function PrivateSection({ employee, editable }: { employee: Employee; editable: boolean }) {
  const { t } = useTranslation()
  const [data, setData] = useState<PrivateData | null>(null)
  const [editing, setEditing] = useState(false)
  const path = `hr/employees/${employee.id}/private`
  const read = useOrgMutation<PrivateData>(() => ({ path, method: 'GET', here: true }), setData)
  const hide = () => { setData(null); setEditing(false) }
  return (
    <section className="space-y-3">
      <CardTitle action={data && <span className="flex gap-2">{editable && !editing && <Button onClick={() => setEditing(true)}>{t('hr.edit')}</Button>}<Button onClick={hide}>{t('hr.private.hide')}</Button></span>}>{t('hr.private.title')}</CardTitle>
      {!data && <Button disabled={read.isPending} onClick={() => read.mutate(undefined)}>{t('hr.private.show')}</Button>}
      <p className="text-sm text-neutral-600">{t('hr.private.logged')}</p>
      <ErrorMessage error={read.error} />
      {data && !editing && <PrivateDetails data={data} />}
      {data && editing && <Editor path={path} data={data} onDone={(saved) => { if (saved) setData(saved); setEditing(false) }} />}
    </section>
  )
}

export function PrivateDetails({ data }: { data: PrivateData }) {
  const { t } = useTranslation()
  const rows = [['birth_date', data.birth_date && showDates(data.birth_date)] as const, ...TEXTS.map((field) => [field, data[field]] as const)]
  return (
    <>
      <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([field, value]) => <div key={field}><dt className="text-sm text-neutral-600">{t(`hr.private.fields.${field}`)}</dt><dd className="break-words">{value || t('hr.none')}</dd></div>)}
      </dl>
      <h3 className="font-semibold">{t('hr.private.dependants')}</h3>
      {data.dependants?.length ? (
        <ul>{data.dependants.map((d, i) => <li key={i}>{showDates([d.name, d.relation, d.birth_date].filter(Boolean).join(' · '))}</li>)}</ul>
      ) : <p>{t('hr.none')}</p>}
    </>
  )
}

function Editor({ path, data, onDone }: { path: string; data: PrivateData; onDone: (saved?: PrivateData) => void }) {
  const { t } = useTranslation()
  const [values, setValues] = useState<PrivateData>(data)
  const people = values.dependants ?? []
  const save = useOrgMutation<PrivateData>(() => ({
    path, method: 'PUT', here: true,
    body: { ...values, birth_date: values.birth_date || null, dependants: people.map((d) => ({ ...d, birth_date: d.birth_date || null })) },
  }), onDone)
  const change = (index: number, part: Partial<(typeof people)[number]>) => setValues({ ...values, dependants: people.map((d, i) => (i === index ? { ...d, ...part } : d)) })
  return (
    <form aria-label={t('hr.private.title')} className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <p className="text-sm text-neutral-600">{t('hr.private.minimum')}</p>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Field type="date" max={isoToday()} label={t('hr.private.fields.birth_date')} value={values.birth_date ?? ''} onChange={(e) => setValues({ ...values, birth_date: e.target.value })} />
        {TEXTS.map((field) => (
          <Field key={field} type={field === 'emergency_phone' ? 'tel' : 'text'} autoComplete="off" maxLength={LIMITS[field]} label={t(`hr.private.fields.${field}`)} value={values[field] ?? ''} onChange={(e) => setValues({ ...values, [field]: e.target.value })} />
        ))}
      </div>
      <fieldset className="space-y-3">
        <legend className="font-semibold">{t('hr.private.dependants')}</legend>
        <p className="text-sm text-neutral-600">{t('hr.private.dependantsHelp')}</p>
        {people.map((d, i) => (
          <div key={i} role="group" aria-label={t('hr.private.dependant', { number: i + 1 })} className="flex flex-wrap items-end gap-3 border-t pt-3">
            <Field label={t('hr.private.dependantName')} required maxLength={120} value={d.name} onChange={(e) => change(i, { name: e.target.value })} />
            <Field label={t('hr.private.relation')} maxLength={60} value={d.relation ?? ''} onChange={(e) => change(i, { relation: e.target.value })} />
            <Field type="date" max={isoToday()} label={t('hr.private.fields.birth_date')} value={d.birth_date ?? ''} onChange={(e) => change(i, { birth_date: e.target.value })} />
            <Button onClick={() => setValues({ ...values, dependants: people.filter((_, x) => x !== i) })}>{t('hr.private.removeDependant')}</Button>
          </div>
        ))}
        {people.length < 20 && <Button onClick={() => setValues({ ...values, dependants: [...people, { name: '', relation: '', birth_date: null }] })}>{t('hr.private.addDependant')}</Button>}
      </fieldset>
      <ErrorMessage error={save.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending}>{t('hr.save')}</Button>
        <Button onClick={() => onDone()}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

import { useTranslation } from 'react-i18next'
import { Field, Form } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { read } from './draft'
import { useDepartments, useSituation, type Entry } from './model'

/** Change le service d'une ligne validée, en analytique seulement (Comptabilité, 11.1). */
export function ReclassForm({ line, onDone }: { line: Entry['lines'][number]; onDone: () => void }) {
  const { t } = useTranslation()
  const departments = useDepartments()
  const places = useSituation().data?.places ?? []
  const save = useOrgMutation<unknown, Record<string, string>>((v) => ({
    path: 'accounting/analytic-entries', here: true,
    body: { line_id: line.id, establishment_id: v.establishment ?? line.establishment_id, department_id: v.department, reason: v.reason, ...(v.amount ? { amount: String(read(v.amount)) } : {}) },
  }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.analytic.reclassSubmit')} onSubmit={save.mutate}>
      <p className="text-sm">{t('accounting.analytic.reclassHelp', { account: `${line.account_number} ${line.account_label}`, department: line.department })}</p>
      {places.length > 1 && (
        <Select name="establishment" label={t('accounting.entry.place')} defaultValue={line.establishment_id}>
          {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      )}
      <Select name="department" label={t('accounting.analytic.newDepartment')} defaultValue="" required>
        <option value="" />
        {departments.data?.filter((d) => d.status === 'actif').map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
      </Select>
      <Field name="amount" inputMode="decimal" label={t('accounting.analytic.reclassAmount')} />
      <Field name="reason" label={t('accounting.analytic.reason')} maxLength={300} required />
    </Form>
  )
}

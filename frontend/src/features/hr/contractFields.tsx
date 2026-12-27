import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { useContractOptions, useOptions, type Terms } from './model'

/** Fonction, durée du travail et salaire : communs au contrat et à l'avenant. */
export function TermsFields({ current, currency }: { current?: Terms; currency?: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const known = useOptions().data?.positions ?? []
  const currencies = useContractOptions().data?.currencies ?? []
  const [changing, setChanging] = useState(!current?.has_salary)
  const positions = current && !known.some((p) => p.id === current.position_id) ? [{ id: current.position_id, name: current.position }, ...known] : known
  return (
    <>
      <Select key={`p${positions.length}`} name="position_id" label={t('hr.position')} required defaultValue={current?.position_id ?? ''}>
        <option value="" disabled>{t('hr.choose')}</option>
        {positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      <Field name="category" label={t('hr.contract.categoryOptional')} defaultValue={current?.category} maxLength={60} />
      <Field name="time" label={t('hr.contract.time')} inputMode="decimal" defaultValue={Number(current?.weekly_hours ?? current?.weekly_days ?? 0) || ''} required />
      <Select name="time_unit" label={t('hr.contract.timeUnit')} defaultValue={current?.weekly_days ? 'jours' : 'heures'}>
        <option value="heures">{t('hr.contract.hoursPerWeek')}</option>
        <option value="jours">{t('hr.contract.daysPerWeek')}</option>
      </Select>
      {canHere('employment_contract.view_salary') && (changing ? (
        <>
          <Field name="salary_amount" label={t(current?.has_salary ? 'hr.contract.newSalary' : 'hr.contract.salaryOptional')} inputMode="decimal" autoComplete="off" required={!!current?.has_salary} />
          <Select key={`c${currencies.length}`} name="salary_currency" label={t('hr.contract.currency')} defaultValue={currency ?? currencies[0]}>
            {currencies.map((c) => <option key={c}>{c}</option>)}
          </Select>
          <Select name="salary_frequency" label={t('hr.contract.frequency')} defaultValue="mois">
            {(['mois', 'semaine', 'jour', 'heure'] as const).map((f) => <option key={f} value={f}>{t(`hr.contract.frequencies.${f}`)}</option>)}
          </Select>
        </>
      ) : <label className="flex gap-2"><input type="checkbox" checked={false} onChange={() => setChanging(true)} /> {t('hr.contract.changeSalary')}</label>)}
    </>
  )
}

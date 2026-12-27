import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { TermsFields } from './contractFields'
import { KINDS, fullName, termsBody, useContractOptions, type Contract, type ContractRow, type Employee } from './model'
import { HrPage } from './shared'

type Values = Record<string, string>

/** Champs du contrat ; le serveur calcule la fin de l'essai et contrôle le reste. */
export function ContractForm({ employeeId, contract, send, pending, error }: { employeeId: string; contract?: Contract; send: (body: object) => void; pending: boolean; error: unknown }) {
  const { t } = useTranslation()
  const options = useContractOptions()
  const known = useHereQuery<ContractRow[]>(`hr/employees/${employeeId}/contracts`)
  const [kind, setKind] = useState<string>(contract?.kind ?? 'duree_indeterminee')
  if (!options.data) return <ErrorMessage error={options.error} />
  const entities = options.data.legal_entities
  const fixed = kind === 'duree_determinee'
  const earlier = known.data?.filter((c) => c.kind === 'duree_determinee' && c.signed_on && c.status !== 'abandonne') ?? []
  const submit = (v: Values) => send({
    ...termsBody(v),
    ...(contract ? { version: contract.version } : { legal_entity_id: v.legal_entity_id }),
    kind, reason: v.reason ?? '', starts_on: v.starts_on, ends_on: v.ends_on || null,
    trial_length: v.trial_length ? Number(v.trial_length) : null, trial_unit: v.trial_unit,
    family_separated: v.family_separated === 'on', needs_permit: v.needs_permit === 'on', renews_id: v.renews_id || null,
  })
  return (
    <Form onSubmit={submit} pending={pending} error={error} submit={t('hr.contract.saveDraft')}>
      {!contract && (
        <Select name="legal_entity_id" label={t('hr.contract.employer')} required defaultValue={entities.length === 1 ? entities[0].id : ''}>
          <option value="" disabled>{t('hr.choose')}</option>
          {entities.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
        </Select>
      )}
      <Select label={t('hr.contract.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
        {KINDS.map((k) => <option key={k} value={k}>{t(`hr.contract.kinds.${k}`)}</option>)}
      </Select>
      <Field name="starts_on" type="date" label={t('hr.startsOn')} defaultValue={contract?.starts_on} required />
      {kind !== 'duree_indeterminee' && <Field name="ends_on" type="date" label={t(fixed ? 'hr.contract.term' : 'hr.contract.termOptional')} defaultValue={contract?.ends_on ?? ''} required={fixed} />}
      {fixed && <Field name="reason" label={t('hr.contract.reason')} defaultValue={contract?.reason} maxLength={300} required />}
      <Field name="trial_length" type="number" min={0} max={1000} label={t('hr.contract.trialOptional')} defaultValue={contract?.trial_length ?? ''} />
      <Select name="trial_unit" label={t('hr.contract.trialUnit')} defaultValue={contract?.trial_unit ?? 'mois'}>
        <option value="mois">{t('hr.contract.months')}</option>
        <option value="jours">{t('hr.contract.days')}</option>
      </Select>
      <TermsFields current={contract?.versions[0]} currency={entities[0]?.currency} />
      {fixed && earlier.length > 0 && (
        <Select key={earlier.length} name="renews_id" label={t('hr.contract.renews')} defaultValue={contract?.renews_id ?? ''}>
          <option value="">{t('hr.contract.renewsNone')}</option>
          {earlier.map((c) => <option key={c.id} value={c.id}>{showDates(`${c.legal_entity} · ${c.starts_on} – ${c.ended_on ?? c.ends_on}`)}</option>)}
        </Select>
      )}
      {fixed && <label className="flex gap-2"><input type="checkbox" name="family_separated" defaultChecked={contract?.family_separated} /> {t('hr.contract.familySeparated')}</label>}
      <label className="flex gap-2"><input type="checkbox" name="needs_permit" defaultChecked={contract?.needs_permit} /> {t('hr.contract.needsPermit')}</label>
    </Form>
  )
}

/** E218 : nouveau contrat, en préparation et sans effet tant qu'il n'est pas signé. */
export function NewContractPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const file = useHereQuery<Employee>(`hr/employees/${id}`)
  const create = useOrgMutation<Contract, object>((body) => ({ path: `hr/employees/${id}/contracts`, here: true, body }), (made) => navigate(`/contrats-travail/${made.id}`, { replace: true }))
  return (
    <HrPage title={t('hr.contract.new')} subtitle={file.data && fullName(file.data)} back={`/salaries/${id}`} loading={file.isPending} error={file.error}>
      <section className="space-y-4">
        <p className="text-sm text-neutral-600">{t('hr.contract.draftHelp')}</p>
        <ContractForm employeeId={id} send={create.mutate} pending={create.isPending} error={create.error} />
      </section>
    </HrPage>
  )
}

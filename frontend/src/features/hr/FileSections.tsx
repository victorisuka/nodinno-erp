import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { CATEGORIES, isoToday, type ContractRow, type DocumentList } from './model'
import { ContractBadge } from './shared'

/** Contrats du salarié, dans le dossier (E217). */
export function ContractsSection({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<ContractRow[]>(`hr/employees/${employeeId}/contracts`)
  return (
    <section className="space-y-3">
      <CardTitle action={editable && canHere('employment_contract.create') && <LinkButton to={`/salaries/${employeeId}/contrat`}>{t('hr.contract.new')}</LinkButton>}>{t('hr.contract.list')}</CardTitle>
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('hr.contract.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <div>
              <p><Link className="font-semibold underline" to={`/contrats-travail/${c.id}`}>{t(`hr.contract.kinds.${c.kind}`)}</Link> · {c.position}</p>
              <p className="text-sm text-neutral-600">{c.legal_entity} · {showDates(c.ended_on ?? c.ends_on ? t('hr.fromTo', { start: c.starts_on, end: c.ended_on ?? c.ends_on }) : t('hr.since', { start: c.starts_on }))}</p>
            </div>
            <ContractBadge row={c} />
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Pièces du dossier : le serveur ne montre que les catégories permises. */
export function DocumentsSection({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const client = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState('')
  const path = `hr/employees/${employeeId}/documents`
  const list = useHereQuery<DocumentList>(path)
  const add = useMutation({
    mutationFn: (form: FormData) => {
      for (const field of ['issued_on', 'expires_on']) if (!form.get(field)) form.delete(field)
      return upload<DocumentList>(path, { organisationId, establishmentId }, form)
    },
    onSuccess: async () => { await client.invalidateQueries({ queryKey: ['org', organisationId] }); setAdding(false) },
  })
  const remove = useOrgMutation<void, string>((id) => ({ path: `hr/documents/${id}`, method: 'DELETE', here: true }), () => setRemoving(''))
  const seen = list.data?.categories ?? []
  if (list.data && seen.length === 0) return null
  const may = editable && canHere('employee.edit')
  return (
    <section className="space-y-3">
      <CardTitle action={may && <Button onClick={() => { add.reset(); setAdding(!adding) }}>{t(adding ? 'common.cancel' : 'hr.papers.add')}</Button>}>{t('hr.papers.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.papers.help')}</p>
      {adding && (
        <form className="card form-grid" aria-label={t('hr.papers.add')} onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
          <Select name="category" label={t('hr.papers.category')} required defaultValue="">
            <option value="" disabled>{t('hr.choose')}</option>
            {CATEGORIES.filter((c) => seen.includes(c)).map((c) => <option key={c} value={c}>{t(`hr.papers.categories.${c}`)}</option>)}
          </Select>
          <Field name="name" label={t('hr.papers.name')} maxLength={120} required />
          <Field name="issued_on" type="date" label={t('hr.papers.issuedOn')} />
          <Field name="expires_on" type="date" label={t('hr.papers.expiresOn')} />
          <Field name="file" type="file" accept="application/pdf,image/jpeg,image/png" label={t('hr.papers.file')} required />
          <ErrorMessage error={add.error} />
          <Button type="submit" disabled={add.isPending}>{t('hr.papers.save')}</Button>
        </form>
      )}
      <ErrorMessage error={list.error ?? remove.error} />
      {list.data?.documents.length === 0 && !adding && <p>{t('hr.papers.none')}</p>}
      <ul className="divide-y">
        {list.data?.documents.map((d) => (
          <li key={d.id} className="space-y-2 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p><strong>{d.name}</strong> · {t(`hr.papers.categories.${d.category}`)}</p>
                {d.expires_on && <p className="text-sm">{d.expires_on < isoToday() ? <Badge tone="critical">{t('hr.papers.expired')}</Badge> : null} {showDates(t('hr.papers.until', { date: d.expires_on }))}</p>}
              </div>
              <span className="flex flex-wrap gap-2">
                <DownloadButton path={`hr/documents/${d.id}`} label={t('hr.papers.open')} />
                {may && <Button aria-label={t('hr.papers.removeNamed', { name: d.name })} onClick={() => setRemoving(removing === d.id ? '' : d.id)}>{t('hr.papers.remove')}</Button>}
              </span>
            </div>
            {removing === d.id && (
              <div className="card space-y-3">
                <p>{t('hr.papers.removeConfirm')}</p>
                <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate(d.id)}>{t('hr.papers.removeForGood')}</Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

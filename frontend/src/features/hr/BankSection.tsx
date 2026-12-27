import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { fullName, type Bank, type BankDetails, type BankList, type Employee } from './model'

const TONES: Record<string, Tone> = { en_vigueur: 'good', en_attente: 'warning' }
const day = (value: string) => new Date(value).toLocaleDateString('fr-FR')

/** Compte de paiement : l'un propose, un autre accorde, le salarié est prévenu (15.3). */
export function BankSection({ employee, editable }: { employee: Employee; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [proposing, setProposing] = useState(false)
  const [kind, setKind] = useState('banque')
  const path = `hr/employees/${employee.id}/bank-accounts`
  const list = useHereQuery<BankList>(path)
  const rows = list.data?.accounts ?? []
  const waiting = rows.some((a) => a.status === 'en_attente')
  const propose = useOrgMutation<BankList, Record<string, string>>((body) => ({ path, body: { ...body, kind }, here: true }), () => setProposing(false))
  return (
    <section className="space-y-3">
      <CardTitle action={editable && canHere('employee.edit_bank') && !waiting && !proposing && list.data && <Button onClick={() => setProposing(true)}>{t('hr.bank.propose')}</Button>}>{t('hr.bank.title')}</CardTitle>
      <ErrorMessage error={list.error} />
      {(proposing || waiting) && <p className="rounded border border-amber-400 bg-amber-50 p-3">{t('hr.bank.warning')} {list.data && t(list.data.told ? 'hr.bank.told' : 'hr.bank.notTold')}</p>}
      {proposing && (
        <div className="card space-y-4">
          <Select label={t('hr.bank.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
            {['banque', 'mobile'].map((k) => <option key={k} value={k}>{t(`hr.bank.kinds.${k}`)}</option>)}
          </Select>
          <Form onSubmit={propose.mutate} pending={propose.isPending} error={propose.error} submit={t('hr.bank.submit')}>
            <Field name="holder" label={t('hr.bank.holder')} defaultValue={fullName(employee)} maxLength={120} required />
            <Field key={`i${kind}`} name="institution" label={t(`hr.bank.institutions.${kind}`)} maxLength={120} required />
            <Field key={`a${kind}`} name="account" type={kind === 'mobile' ? 'tel' : 'text'} label={t(`hr.bank.numbers.${kind}`)} maxLength={60} autoComplete="off" required />
          </Form>
          <Button onClick={() => setProposing(false)}>{t('common.cancel')}</Button>
        </div>
      )}
      {list.data && rows.length === 0 && !proposing && <p>{t('hr.bank.none')}</p>}
      <ul className="divide-y">{rows.map((a) => <Row key={a.id} row={a} />)}</ul>
      {rows.some((a) => a.readable) && <p className="text-sm text-neutral-600">{t('hr.bank.revealNote')}</p>}
    </section>
  )
}

function Row({ row }: { row: Bank }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [shown, setShown] = useState<BankDetails | null>(null)
  const reveal = useOrgMutation<BankDetails>(() => ({ path: `hr/bank-accounts/${row.id}/reveal`, here: true }), setShown)
  const decide = useOrgMutation<BankList, string>((answer) => ({ path: `hr/bank-accounts/${row.id}/${answer}`, here: true }), () => setShown(null))
  const withdraw = row.status === 'en_attente' && row.mine && canHere('employee.edit_bank')
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2"><strong>{t(`hr.bank.kinds.${row.kind}`)} …{row.hint}</strong> <Badge tone={TONES[row.status]}>{t(`hr.bank.statuses.${row.status}`)}</Badge></p>
      <p className="text-sm text-neutral-600">
        {t('hr.bank.proposed', { name: row.proposed_by, date: day(row.created_at) })}
        {row.decided_at && ` · ${t('hr.bank.decided', { name: row.decided_by, date: day(row.decided_at) })}`}
      </p>
      {shown && <p className="break-words font-mono text-sm">{[shown.holder, shown.institution, shown.account].join(' · ')}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {row.readable && !shown && <Button aria-label={t('hr.bank.revealNamed', { hint: row.hint })} disabled={reveal.isPending} onClick={() => reveal.mutate(undefined)}>{t('hr.bank.reveal')}</Button>}
        {row.decidable && <Button variant="primary" disabled={decide.isPending} onClick={() => decide.mutate('confirm')}>{t('hr.bank.confirm')}</Button>}
        {(row.decidable || withdraw) && <Button disabled={decide.isPending} onClick={() => decide.mutate('reject')}>{t(row.mine ? 'hr.bank.withdraw' : 'hr.bank.reject')}</Button>}
      </div>
      {row.status === 'en_attente' && row.mine && <p className="text-sm">{t('hr.bank.mine')}</p>}
      <ErrorMessage error={reveal.error ?? decide.error} />
    </li>
  )
}

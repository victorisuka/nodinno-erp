import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import type { BankAccount, BankDetails, Supplier } from './model'

const TONES: Record<string, Tone> = { en_vigueur: 'good', en_attente: 'warning' }
const day = (value: string) => new Date(value).toLocaleDateString('fr-FR')

/** Coordonnées bancaires : l'un propose, un autre valide (RG-FOU-03). */
export function BankSection({ supplier, editable }: { supplier: Supplier; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [proposing, setProposing] = useState(false)
  const path = `purchasing/suppliers/${supplier.id}/bank-accounts`
  const accounts = useHereQuery<BankAccount[]>(path)
  const propose = useOrgMutation<BankAccount[], Record<string, string>>((body) => ({ path, body, here: true }), () => setProposing(false))
  const waiting = accounts.data?.some((a) => a.status === 'en_attente')
  return (
    <section className="space-y-4">
      <CardTitle action={editable && canHere('supplier.edit_bank') && !waiting && !proposing && accounts.data && <Button onClick={() => setProposing(true)}>{t('purchasing.bank.propose')}</Button>}>
        {t('purchasing.bank.title')}
      </CardTitle>
      <ErrorMessage error={accounts.error} />
      {(proposing || waiting) && <p className="rounded border border-amber-400 bg-amber-50 p-3">{t('purchasing.bank.warning')}</p>}
      {proposing && (
        <Form onSubmit={propose.mutate} pending={propose.isPending} error={propose.error} submit={t('purchasing.bank.submit')}>
          <Field name="holder" label={t('purchasing.bank.holder')} defaultValue={supplier.name} maxLength={120} required />
          <Field name="bank" label={t('purchasing.bank.bank')} maxLength={120} required />
          <Field name="account" label={t('purchasing.bank.number')} maxLength={60} autoComplete="off" required />
          <Field name="swift" label={t('purchasing.bank.swift')} maxLength={20} />
          <Button onClick={() => setProposing(false)}>{t('common.cancel')}</Button>
        </Form>
      )}
      {accounts.data?.length === 0 && <p>{t('purchasing.bank.none')}</p>}
      <ul className="divide-y">{accounts.data?.map((a) => <Account key={a.id} account={a} editable={editable} />)}</ul>
      {!!accounts.data?.length && <p className="text-sm text-neutral-600">{t('purchasing.bank.revealNote')}</p>}
    </section>
  )
}

function Account({ account: a, editable }: { account: BankAccount; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [shown, setShown] = useState<BankDetails | null>(null)
  const reveal = useOrgMutation<BankDetails>(() => ({ path: `purchasing/bank-accounts/${a.id}/reveal`, here: true }), setShown)
  const decide = useOrgMutation((answer: string) => ({ path: `purchasing/bank-accounts/${a.id}/${answer}`, here: true }))
  const pending = a.status === 'en_attente' && editable && canHere('supplier.approve_bank')
  return (
    <li className="space-y-2">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{t('purchasing.bank.account', { hint: a.hint })}</strong>
        <Badge tone={TONES[a.status!]}>{t(`purchasing.bank.statuses.${a.status}`)}</Badge>
      </p>
      <p className="text-sm text-neutral-600">
        {t('purchasing.bank.proposed', { name: a.proposed_by, date: day(a.created_at) })}
        {a.decided_at && ` · ${t('purchasing.bank.decided', { name: a.decided_by, date: day(a.decided_at) })}`}
      </p>
      {shown && <p className="font-mono text-sm">{[shown.holder, shown.bank, shown.account, shown.swift].filter(Boolean).join(' · ')}</p>}
      <div className="flex flex-wrap items-center gap-2">
        {!shown && <Button disabled={reveal.isPending} aria-label={t('purchasing.bank.revealNamed', { hint: a.hint })} onClick={() => reveal.mutate(undefined)}>{t('purchasing.bank.reveal')}</Button>}
        {pending && !a.mine && <Button variant="primary" disabled={decide.isPending} onClick={() => decide.mutate('confirm')}>{t('purchasing.bank.confirm')}</Button>}
        {pending && <Button disabled={decide.isPending} onClick={() => decide.mutate('reject')}>{t(a.mine ? 'purchasing.bank.withdraw' : 'purchasing.bank.reject')}</Button>}
      </div>
      {a.status === 'en_attente' && a.mine && <p className="text-sm">{t('purchasing.bank.mine')}</p>}
      <ErrorMessage error={reveal.error ?? decide.error} />
    </li>
  )
}

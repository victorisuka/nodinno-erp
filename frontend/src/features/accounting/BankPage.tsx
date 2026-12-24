import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ImportStatement } from './ImportStatement'
import { BANK_TONES, hasStatement, type BankStatementRow, type Treasury, type TreasuryAccount } from './model'
import { LedgerFrame } from './shared'

/** Trésorerie de la société : soldes, relevés et comptes de passage (Comptabilité, 9.1). */
export function BankPage() {
  const { t } = useTranslation()
  return (
    <LedgerFrame title={t('menu.accounting.bank')} help={t('accounting.bank.help')}>
      {(situation) => (situation.ledger!.status === 'actif' ? <Accounts /> : <p>{t('accounting.entry.inactive')}</p>)}
    </LedgerFrame>
  )
}

function Accounts() {
  const { t } = useTranslation()
  const found = useHereQuery<Treasury>('accounting/treasury')
  const data = found.data
  return (
    <>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && data.accounts.length === 0 && <p>{t('accounting.bank.noJournal')} <Link className="underline" to="/journaux-comptables">{t('accounting.bank.toJournals')}</Link></p>}
      {data?.accounts.map((a) => <Account key={a.journal_id} account={a} />)}
      {data && data.clearing.length > 0 && (
        <section className="space-y-3">
          <CardTitle>{t('accounting.bank.clearing')}</CardTitle>
          <p className="text-sm text-neutral-600">{t('accounting.bank.clearingHelp')}</p>
          <ul className="divide-y text-sm">
            {data.clearing.map((c) => (
              <li key={c.account_id} className="flex flex-wrap justify-between gap-3 py-2">
                <Link className="underline" to={`/grand-livre/${c.account_id}`}>{c.number} {c.label}</Link>
                <span className="tabular-nums">{amount(c.balance, data.currency)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

function Account({ account }: { account: TreasuryAccount }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [open, setOpen] = useState<'' | 'import' | 'list' | 'edit'>('')
  const can = canHere('bank_statement.manage') && hasStatement(account)
  const show = (name: typeof open) => setOpen(open === name ? '' : name)
  const last = account.statement
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="font-semibold">{account.label}</h2>
          <p className="text-sm text-neutral-600">{[t(`accounting.journal.types.${account.type}`), account.account_number, account.bank, account.hint && `…${account.hint}`].filter(Boolean).join(' · ')}</p>
        </div>
        <p className="text-right"><strong className="text-lg tabular-nums">{amount(account.balance, account.currency)}</strong><span className="block text-sm text-neutral-600">{t('accounting.bank.bookBalance')}</span></p>
      </div>
      {account.till !== null && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {Number(account.till_gap) === 0
            ? <Badge tone="good">{t('accounting.bank.tillAgrees')}</Badge>
            : <><Badge tone="warning">{t('accounting.bank.tillGap')}</Badge> {t('accounting.bank.tillGapDetail', { till: amount(account.till, account.currency), gap: amount(account.till_gap, account.currency) })}</>}
        </p>
      )}
      {hasStatement(account) && (
        <>
          <p className="flex flex-wrap items-center gap-2 text-sm">
            {last ? (
              <>
                <Badge tone={BANK_TONES[last.status]}>{t(`accounting.bank.statuses.${last.status}`)}</Badge>
                <Link className="underline" to={`/rapprochement-bancaire/${last.id}`}>{last.name}</Link>
                {showDates(t('accounting.bank.until', { end: last.ends_on }))} · {amount(last.closing_balance, last.currency)}
                {account.waiting > 0 && ` · ${t('accounting.bank.waiting', { count: account.waiting })}`}
              </>
            ) : t('accounting.bank.noStatement')}
          </p>
          <div className="flex flex-wrap gap-2">
            {can && <Button variant={open === 'import' ? 'secondary' : 'primary'} aria-expanded={open === 'import'} aria-label={t('accounting.bank.importNamed', { name: account.label })} onClick={() => show('import')}>{t('accounting.bank.import')}</Button>}
            {last && <Button aria-expanded={open === 'list'} onClick={() => show('list')}>{t('accounting.bank.statements')}</Button>}
            {can && <Button aria-expanded={open === 'edit'} onClick={() => show('edit')}>{t('accounting.bank.details')}</Button>}
          </div>
          {open === 'import' && <ImportStatement account={account} onDone={(id) => navigate(`/rapprochement-bancaire/${id}`)} />}
          {open === 'list' && <Statements journal={account.journal_id} />}
          {open === 'edit' && <Details account={account} onDone={() => setOpen('')} />}
        </>
      )}
    </section>
  )
}

function Statements({ journal }: { journal: string }) {
  const { t } = useTranslation()
  const found = useHereQuery<BankStatementRow[]>(`accounting/bank-statements?journal=${journal}`)
  return (
    <>
      <ErrorMessage error={found.error} />
      <ul className="divide-y text-sm">
        {found.data?.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span className="flex flex-wrap items-center gap-2">
              <Badge tone={BANK_TONES[s.status]}>{t(`accounting.bank.statuses.${s.status}`)}</Badge>
              <Link className="underline" to={`/rapprochement-bancaire/${s.id}`}>{s.name}</Link>
              {showDates(t('accounting.bank.period', { start: s.starts_on, end: s.ends_on }))}
            </span>
            <span className="tabular-nums">{amount(s.closing_balance, s.currency)}</span>
          </li>
        ))}
      </ul>
    </>
  )
}

function Details({ account, onDone }: { account: TreasuryAccount; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<unknown, Record<string, string>>((v) => ({
    path: `accounting/treasury/accounts/${account.journal_id}`, method: 'PUT', here: true, body: { bank: v.bank, ...(v.number.trim() ? { number: v.number } : {}) },
  }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate}>
      <Field name="bank" label={t('accounting.bank.bank')} maxLength={100} defaultValue={account.bank} />
      <Field name="number" label={t('accounting.bank.number')} maxLength={60} autoComplete="off" placeholder={account.hint && `…${account.hint}`} />
      <p className="text-sm text-neutral-600">{t('accounting.bank.numberHelp')}</p>
    </Form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Area } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { PaymentForm } from '@/features/socle/PaymentForm'
import { showDates } from '@/lib/dates'
import { INSTALMENT_TONES, OPEN, shown, type Booking, type Contract, type Deposit, type Instalment } from './model'

/** Échéancier du contrat signé, argent reçu, relances (9.4). */
export function DepositsCard({ row, contract }: { row: Booking; contract: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [paying, setPaying] = useState(false)
  const open = OPEN.includes(row.status) || row.status === 'en_cours'
  const next = contract.instalments.find((i) => Number(i.left) > 0 && i.due_on)
  const showForm = open && canHere('payment.create')
  return (
    <section className="space-y-3">
      <CardTitle action={showForm && <Button onClick={() => setPaying(!paying)}>{t(paying ? 'common.cancel' : 'banquets.deposit.record')}</Button>}>{t('banquets.deposit.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.deposit.received', { value: amount(contract.received, contract.currency), total: amount(contract.total, contract.currency) })}</p>
      {paying && showForm && <PaymentForm customer={{ id: row.customer_id, name: row.customer }} originType="event_booking" originId={row.id} amount={next?.left} onDone={() => setPaying(false)} />}
      <ul className="divide-y">{contract.instalments.map((line) => <InstalmentLine key={line.id} line={line} open={open} />)}</ul>
      {contract.deposits.length > 0 && <DepositList rows={contract.deposits} currency={contract.currency} />}
      {contract.reminders.length > 0 && (
        <div className="text-sm">
          <h3 className="font-semibold">{t('banquets.deposit.reminders')}</h3>
          <ul>{contract.reminders.map((r) => <li key={r.id}>{shown(r.created_at)} · {r.email} · {amount(r.amount, r.currency)} · {t(`banquets.quote.sendingStatuses.${r.status}`)}</li>)}</ul>
        </div>
      )}
    </section>
  )
}

export function DepositList({ rows, currency }: { rows: Deposit[]; currency: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <div className="text-sm">
      <h3 className="font-semibold">{t('banquets.deposit.payments')}</h3>
      <ul>
        {rows.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center gap-2 py-1">
            {canHere('payment.view') ? <Link className="underline" to={`/encaissements/${p.id}`}>{p.number}</Link> : <span>{p.number}</span>}
            <span>{showDates(p.received_at.slice(0, 10))} · {p.method} · {amount(p.amount, p.currency)}{p.currency !== currency && ` (${amount(p.value, currency)})`}</span>
            {p.awaits_validation && <Badge tone="warning">{t('banquets.deposit.toValidate')}</Badge>}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function InstalmentLine({ line, open, children }: { line: Instalment; open: boolean; children?: React.ReactNode }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [reminding, setReminding] = useState(false)
  const remind = useOrgMutation<null, Record<string, string>>((v) => ({ path: `events/instalments/${line.id}/remind`, here: true, body: { email: v.email, message: v.message } }), () => setReminding(false))
  const name = t(`banquets.deposit.kinds.${line.kind}`)
  const waiting = open && line.due_on !== null && Number(line.left) > 0
  return (
    <li className="space-y-2 py-3">
      {children}
      <p className="flex flex-wrap items-center gap-2">
        <strong>{amount(line.amount, line.currency)}</strong>
        <span>{name}{line.percent && ` (${line.percent.replace('.', ',')} %)`}{line.due_on && `, ${t('banquets.deposit.dueOn', { date: showDates(line.due_on) })}`}</span>
        {(open || line.state === 'recue') && <Badge tone={INSTALMENT_TONES[line.state]}>{t(`banquets.deposit.states.${line.state}`)}</Badge>}
        {open && line.state !== 'recue' && line.state !== 'solde' && line.left !== line.amount && <span className="text-sm">{t('banquets.deposit.left', { value: amount(line.left, line.currency) })}</span>}
        {waiting && canHere('event.edit') && <Button aria-label={t('banquets.deposit.remindNamed', { name, date: showDates(line.due_on!) })} onClick={() => setReminding(!reminding)}>{t(reminding ? 'common.cancel' : 'banquets.deposit.remind')}</Button>}
      </p>
      {waiting && reminding && (
        <Form pending={remind.isPending} error={remind.error} submit={t('banquets.deposit.sendReminder')} onSubmit={remind.mutate}>
          <p className="text-sm text-neutral-600">{t('banquets.deposit.remindHelp')}</p>
          <Field name="email" type="email" label={t('banquets.deposit.email')} />
          <Area name="message" label={t('banquets.quote.message')} maxLength={2000} />
        </Form>
      )}
    </li>
  )
}

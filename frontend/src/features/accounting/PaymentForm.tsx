import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { CreditorField } from './CreditorField'
import { read } from './draft'
import { isTaken, type PayableList, type PaymentOrder } from './model'
import { advance, type OrderBody, type OrderLine } from './order'

const mayWithhold = (kind: string) => kind === 'facture' || kind === 'frais'

export function PaymentForm({ initial, order, currency, journals, today, pending, error, submit, onSubmit }: {
  initial: OrderLine[]; order?: PaymentOrder; currency?: string; journals: PayableList['journals']; today: string
  pending: boolean; error: unknown; submit: string; onSubmit: (body: OrderBody) => void
}) {
  const { t } = useTranslation()
  const [lines, setLines] = useState(() => (initial.length ? initial : [advance()]))
  const [journalId, setJournal] = useState(order?.journal_id ?? '')
  const journal = journals.find((j) => j.id === journalId)
  const [method, setMethod] = useState<string>(order?.method ?? '')
  const [money, setMoney] = useState(order?.currency ?? currency ?? '')
  const [day, setDay] = useState(order?.planned_on ?? today)
  const [note, setNote] = useState(order?.note ?? '')
  const set = (key: number, values: Partial<OrderLine>) => setLines(lines.map((l) => (l.key === key ? { ...l, ...values } : l)))
  const total = lines.reduce((sum, l) => sum + (isTaken(l.kind) ? -1 : 1) * (read(l.amount) || 0) - (read(l.withheld) || 0), 0)
  const fixed = lines.some((l) => l.objectId)
  function chooseJournal(id: string) {
    const found = journals.find((j) => j.id === id)
    setJournal(id)
    if (found && !(found.methods as string[]).includes(method)) setMethod(found.methods[0] ?? '')
    if (found?.currency && !fixed) setMoney(found.currency)
  }
  if (journals.length === 0) return <p>{t('accounting.payment.noJournal')}</p>
  return (
    <form className="space-y-5" onSubmit={(e) => {
      e.preventDefault()
      onSubmit({
        journal_id: journalId, method, currency: money, planned_on: day, note,
        lines: lines.map((l) => ({
          kind: l.kind, amount: String(read(l.amount)), ...(l.objectId ? { object_id: l.objectId } : { ...l.creditor, number: l.number }), ...(read(l.withheld) ? { withheld: String(read(l.withheld)) } : {}),
        })),
      })
    }}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Select label={t('accounting.payment.journal')} value={journalId} onChange={(e) => chooseJournal(e.target.value)} required>
          <option value="" disabled>{t('accounting.choose')}</option>
          {journals.map((j) => <option key={j.id} value={j.id}>{j.code} {j.label}</option>)}
        </Select>
        <Select label={t('accounting.payment.method')} value={method} onChange={(e) => setMethod(e.target.value)} disabled={!journal} required>
          {!journal && <option value="">{t('accounting.payment.journalFirst')}</option>}
          {journal?.methods.map((m) => <option key={m} value={m}>{t(`accounting.payment.methods.${m}`)}</option>)}
        </Select>
        <Field label={t('accounting.entry.currency')} value={money} maxLength={3} readOnly={fixed} onChange={(e) => setMoney(e.target.value.toUpperCase())} required />
        <Field type="date" label={t('accounting.payment.plannedOn')} value={day} onChange={(e) => setDay(e.target.value)} required />
        <div className="sm:col-span-2 lg:col-span-4"><Field label={t('accounting.payment.note')} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></div>
      </div>
      {lines.map((l) => {
        const name = [l.party, l.number].filter(Boolean).join(' ')
        return (
          <fieldset key={l.key} className="grid items-end gap-3 rounded border border-neutral-200 p-3 sm:grid-cols-2 lg:grid-cols-4">
            <legend className="flex flex-wrap items-center gap-2 px-1 text-sm font-semibold">{l.objectId && name} <Badge>{t(`accounting.payment.kinds.${l.kind}`)}</Badge></legend>
            {!l.objectId && (
              <>
                <CreditorField initial={l.party} onChange={(c) => set(l.key, { creditor: c })} />
                <Field label={t('accounting.payment.advanceNumber')} value={l.number} maxLength={60} onChange={(e) => set(l.key, { number: e.target.value })} />
              </>
            )}
            <Field label={t(isTaken(l.kind) ? 'accounting.payment.taken' : 'accounting.payment.amount')} inputMode="decimal" value={l.amount} onChange={(e) => set(l.key, { amount: e.target.value })} required />
            {mayWithhold(l.kind) && <Field label={t('accounting.payment.withheld')} inputMode="decimal" value={l.withheld} onChange={(e) => set(l.key, { withheld: e.target.value })} />}
            {lines.length > 1 && <Button aria-label={t('accounting.payment.removeNamed', { name })} onClick={() => setLines(lines.filter((x) => x.key !== l.key))}>{t('accounting.entry.remove')}</Button>}
          </fieldset>
        )
      })}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button onClick={() => setLines([...lines, advance()])}>{t('accounting.payment.addAdvance')}</Button>
        <p role="status">{t('accounting.payment.out')} <strong className="tabular-nums">{amount(total, money)}</strong></p>
      </div>
      <ErrorMessage error={error} />
      <Button type="submit" variant="primary" disabled={pending || !journal || !(total > 0) || lines.some((l) => !l.objectId && !l.creditor)}>{submit}</Button>
    </form>
  )
}

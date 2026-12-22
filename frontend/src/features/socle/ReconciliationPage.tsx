import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import type { components } from '@/api/schema'
import { ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount, upload } from './billing'

type Method = components['schemas']['PaymentMethod']
type Statement = components['schemas']['BankStatement']
type Detail = components['schemas']['BankStatementDetail']
type Line = components['schemas']['BankStatementLine']
type PaymentRow = components['schemas']['PaymentRow']

const RECONCILED = ['virement', 'cheque', 'mobile_money', 'carte']

/** E58 Rapprochement : relevés importés, pointage, écarts (section 6.5). */
export function ReconciliationPage() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const methods = useHereQuery<Method[]>('socle/payment-methods?all=1')
  const usable = (methods.data ?? []).filter((m) => RECONCILED.includes(m.kind))
  const [methodId, setMethodId] = useState('')
  const method = usable.find((m) => m.id === (methodId || usable[0]?.id))
  const statements = useHereQuery<Statement[]>('socle/bank-statements')
  const [chosen, setChosen] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  if (!establishmentId) {
    return <AdminPage title={t('menu.socle.reconciliation')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  async function send(file: File) {
    if (!method) return
    setBusy(true)
    setError(null)
    const form = new FormData()
    form.append('method_id', method.id)
    form.append('file', file)
    try {
      const created = await upload<Detail>('socle/bank-statements', { organisationId, establishmentId }, form)
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      setChosen(created.id)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <AdminPage title={t('menu.socle.reconciliation')} loading={statements.isPending} error={statements.error}>
      <p className="text-sm text-neutral-600">{t('reconciliation.intro')}</p>
      <div className="flex flex-wrap items-end gap-3">
        <Select label={t('payments.method')} value={method?.id ?? ''} onChange={(e) => setMethodId(e.target.value)}>
          {usable.map((m) => <option key={m.id} value={m.id}>{m.name} ({m.currency})</option>)}
        </Select>
        <label className="text-sm">
          {t('reconciliation.file')}{' '}
          <input type="file" accept=".csv,text/csv" disabled={!method || busy}
            onChange={(e) => { const file = e.target.files?.[0]; if (file) void send(file); e.target.value = '' }} />
        </label>
      </div>
      <ErrorMessage error={error} />
      <ul className="divide-y">
        {statements.data?.map((s) => (
          <li key={s.id} className="py-2">
            <button type="button" className="underline" onClick={() => setChosen(chosen === s.id ? null : s.id)}>{s.name}</button>
            {' '}· {s.method_name} · {new Date(s.created_at).toLocaleString('fr-FR')} ·{' '}
            {t('reconciliation.counts', { matched: s.counts.pointe ?? 0, gap: s.counts.ecart ?? 0, open: s.counts.non_pointe ?? 0 })}
          </li>
        ))}
      </ul>
      {chosen && <StatementLines id={chosen} />}
      {method && <Unmatched methodId={method.id} />}
    </AdminPage>
  )
}

function StatementLines({ id }: { id: string }) {
  const { t } = useTranslation()
  const statement = useHereQuery<Detail>(`socle/bank-statements/${id}`)
  const [open, setOpen] = useState<string | null>(null)
  const unmatch = useOrgMutation<Line, string>((lineId) => ({ path: `socle/statement-lines/${lineId}/unmatch`, here: true }))
  const s = statement.data
  if (!s) return null
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{s.name}</h2>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left">
            <th>{t('account.date')}</th><th>{t('payments.amount')}</th><th>{t('payments.reference')}</th>
            <th>{t('reconciliation.label')}</th><th>{t('reconciliation.state')}</th><th />
          </tr>
        </thead>
        <tbody>
          {s.lines.map((line) => (
            <tr key={line.id} className="border-t align-top">
              <td>{showDates(line.date)}</td>
              <td>{amount(line.amount, s.currency)}</td>
              <td>{line.reference}</td>
              <td>{line.label}</td>
              <td className={line.status === 'ecart' ? 'font-medium text-amber-700' : ''}>
                {t(`reconciliation.statuses.${line.status}`)}
                {line.payment_number && ` · ${line.payment_number}`}
                {line.difference && ` · ${t('reconciliation.difference', { value: amount(line.difference, s.currency) })}`}
              </td>
              <td>
                {line.status === 'non_pointe' ? (
                  <button type="button" className="underline" onClick={() => setOpen(open === line.id ? null : line.id)}>
                    {t('reconciliation.match')}
                  </button>
                ) : (
                  <button type="button" className="underline" onClick={() => unmatch.mutate(line.id)}>{t('reconciliation.unmatch')}</button>
                )}
                {open === line.id && <Suggestions lineId={line.id} currency={s.currency} onDone={() => setOpen(null)} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <ErrorMessage error={unmatch.error} />
    </section>
  )
}

function Suggestions({ lineId, currency, onDone }: { lineId: string; currency: string; onDone: () => void }) {
  const { t } = useTranslation()
  const list = useHereQuery<PaymentRow[]>(`socle/statement-lines/${lineId}/suggestions`)
  const match = useOrgMutation<Line, string>(
    (paymentId) => ({ path: `socle/statement-lines/${lineId}/match`, here: true, body: { payment_id: paymentId } }),
    onDone,
  )
  return (
    <div className="mt-1 space-y-1">
      {list.data?.length === 0 && <p>{t('reconciliation.noCandidate')}</p>}
      {list.data?.map((p) => (
        <p key={p.id}>
          <button type="button" className="underline" onClick={() => match.mutate(p.id)}>
            {p.number} · {amount(p.amount, currency)} · {p.customer_name} · {p.reference || '—'}
          </button>
        </p>
      ))}
      <ErrorMessage error={match.error} />
    </div>
  )
}

function Unmatched({ methodId }: { methodId: string }) {
  const { t } = useTranslation()
  const list = useHereQuery<PaymentRow[]>(`socle/unmatched-payments?method=${methodId}`)
  if (!list.data?.length) return null
  return (
    <section className="text-sm">
      <h2 className="font-medium">{t('reconciliation.unmatchedPayments')}</h2>
      {list.data.map((p) => (
        <p key={p.id}>{p.number} · {new Date(p.received_at).toLocaleDateString('fr-FR')} · {amount(p.amount, p.currency)} · {p.reference || '—'}</p>
      ))}
    </section>
  )
}


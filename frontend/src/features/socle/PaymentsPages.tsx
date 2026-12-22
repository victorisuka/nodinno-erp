import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, openPdf } from './billing'
import { ExportPanel } from './ExportPanel'
import { PaymentForm } from './PaymentForm'

type Row = components['schemas']['PaymentRow']
type Payment = components['schemas']['Payment']
type Method = components['schemas']['PaymentMethod']
type Account = components['schemas']['Account']
type Page = { count: number; next: string | null; results: Row[] }

const STATUSES = ['saisi', 'valide', 'partiellement_affecte', 'affecte', 'contrepasse', 'rembourse']
const KINDS = ['carte', 'virement', 'cheque', 'mobile_money', 'especes', 'bon_cadeau']

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

const TONES: Record<string, Tone> = { saisi: 'warning', valide: 'info', partiellement_affecte: 'info', affecte: 'good', contrepasse: 'critical' }

/** E50 : liste des encaissements, filtres par moyen et état. */
export function PaymentsPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId, canHere } = useOrganisation()
  const [status, setStatus] = useState('')
  const [method, setMethod] = useState('')
  const [page, setPage] = useState(1)
  const [creating, setCreating] = useState(false)
  const methods = useHereQuery<Method[]>('socle/payment-methods?all=1')
  const list = useHereQuery<Page>(`socle/payments?${new URLSearchParams({ status, method, page: String(page) })}`)
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.payments')} />
  return (
    <AdminPage title={t('menu.socle.payments')} loading={list.isPending} error={list.error}
      actions={canHere('payment.create') && (
        <Button variant={creating ? 'secondary' : 'primary'} onClick={() => setCreating(!creating)}>{t(creating ? 'common.cancel' : 'payments.new')}</Button>
      )}>
      {creating && <PaymentForm onDone={(payment) => navigate(`/encaissements/${payment.id}`)} />}
      <div className="grid grid-cols-2 gap-3">
        <Select label={t('customers.status')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          {STATUSES.map((s) => <option key={s} value={s}>{t(`payments.statuses.${s}`)}</option>)}
        </Select>
        <Select label={t('payments.method')} value={method} onChange={(e) => { setMethod(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          {methods.data?.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
        </Select>
      </div>
      {list.data?.results.length === 0 && <p>{t('payments.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <span className="float-right ml-3"><Badge tone={TONES[row.status ?? '']}>{t(`payments.statuses.${row.status}`)}</Badge></span>
            <Link to={`/encaissements/${row.id}`} className="underline">{row.number}</Link>
            {' '}· {row.customer_name} · {amount(row.amount, row.currency)} · {row.method_name}
            <span className="block text-sm text-neutral-600">
              {new Date(row.received_at).toLocaleString('fr-FR')}
              {Number(row.available) > 0 && ` · ${t('payments.available', { value: amount(row.available, row.currency) })}`}
            </span>
          </li>
        ))}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
      <ExportPanel path="socle/exports/payments" info={t('export.payments')} />
    </AdminPage>
  )
}

/** Fiche d'un encaissement : affectations, validation, reçu. */
export function PaymentPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere, organisationId } = useOrganisation()
  const payment = useHereQuery<Payment>(`socle/payments/${id}`)
  const account = useHereQuery<Account>(
    `socle/customers/${payment.data?.customer_id}/account`,
    !!payment.data && Number(payment.data.available) > 0,
  )
  const [receiptError, setReceiptError] = useState<unknown>(null)
  const validate = useOrgMutation<Payment, void>(() => ({ path: `socle/payments/${id}/validate`, here: true }))
  const allocate = useOrgMutation<Payment, Record<string, unknown>>((body) => ({
    path: `socle/payments/${id}/allocations`,
    body,
    here: true,
  }))
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.payments')} />
  const p = payment.data
  const free = p ? Number(p.available) : 0
  return (
    <AdminPage title={p?.number ?? t('menu.socle.payments')} back="/encaissements" loading={payment.isPending} error={payment.error}>
      {p && (
        <div className="space-y-4">
          <p>
            <strong>{t(`payments.statuses.${p.status}`)}</strong> ·{' '}
            <Link className="underline" to={`/clients/${p.customer_id}`}>{p.customer_name}</Link> · {p.method_name}
          </p>
          <table className="text-sm">
            <tbody>
              <tr><td className="pr-4">{t('payments.amount')}</td><td>{amount(p.amount, p.currency)}</td></tr>
              {p.main_currency !== p.currency && (
                <tr><td className="pr-4">{t('invoices.counterValue', { currency: p.main_currency })}</td>
                  <td>{amount(Number(p.amount) * Number(p.exchange_rate), p.main_currency)}</td></tr>
              )}
              <tr><td className="pr-4">{t('payments.received')}</td><td>{new Date(p.received_at).toLocaleString('fr-FR')}</td></tr>
              {p.reference && <tr><td className="pr-4">{t('payments.reference')}</td><td>{p.reference}</td></tr>}
              {Object.entries(p.details as Record<string, string>).map(([k, v]) => (
                <tr key={k}><td className="pr-4">{t(`payments.details.${k}`)}</td><td>{k === 'last4' ? `•••• ${v}` : v}</td></tr>
              ))}
              {p.origin_id && <tr><td className="pr-4">{t('payments.depositFor')}</td><td>{p.origin_id}</td></tr>}
              {p.comment && <tr><td className="pr-4">{t('payments.comment')}</td><td>{p.comment}</td></tr>}
              <tr className="font-medium"><td className="pr-4">{t('payments.availableLabel')}</td><td>{amount(p.available, p.currency)}</td></tr>
            </tbody>
          </table>

          <section>
            <h2 className="text-lg font-medium">{t('payments.allocations')}</h2>
            {p.allocations.length === 0 && <p className="text-sm">{t('payments.noAllocation')}</p>}
            <ul className="text-sm">
              {p.allocations.map((a) => (
                <li key={`${a.invoice_id}-${a.created_at}`}>
                  <Link className="underline" to={`/factures/${a.invoice_id}`}>{a.invoice_number}</Link> :{' '}
                  {amount(a.amount, p.currency)}
                  {Number(a.amount) < 0 && ` (${t('payments.released')})`}
                  {a.invoice_currency !== p.currency && ` → ${amount(a.invoice_amount, a.invoice_currency)}`}
                </li>
              ))}
            </ul>
          </section>

          {p.operations.length > 0 && (
            <section>
              <h2 className="text-lg font-medium">{t('operations.title')}</h2>
              <ul className="text-sm">
                {p.operations.map((op) => (
                  <li key={`${op.kind}-${op.created_at}`}>
                    {t(`operations.kinds.${op.kind}`)} · {amount(op.amount, p.currency)} ·{' '}
                    {new Date(op.created_at).toLocaleString('fr-FR')} · {op.reason}
                    {op.reference && ` · ${op.reference}`}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {p.status !== 'contrepasse' && Number(p.refunded) === 0 && canHere('payment.reverse') && <ReverseForm payment={p} />}
          {free > 0 && canHere('payment.refund') && <RefundForm payment={p} />}

          {p.status === 'saisi' && canHere('payment.create') && (
            <div className="space-y-2">
              <p className="text-sm">{t('payments.toValidate')}</p>
              <Button variant="primary" onClick={() => validate.mutate()} disabled={validate.isPending}>{t('payments.validate')}</Button>
              <ErrorMessage error={validate.error} />
            </div>
          )}

          {free > 0 && canHere('payment.create') && (
            <section className="space-y-2">
              <h2 className="text-lg font-medium">{t('payments.allocate')}</h2>
              {account.data?.invoices.length === 0 && <p className="text-sm">{t('payments.nothingDue')}</p>}
              <ul className="space-y-1 text-sm">
                {account.data?.invoices.map((i) => (
                  <li key={i.invoice_id}>
                    {i.number} · {t('payments.due', { value: amount(i.balance_due, i.currency) })}{' '}
                    <button type="button" className="underline" onClick={() => allocate.mutate({ allocations: [{ invoice_id: i.invoice_id }] })}>
                      {t('payments.allocateHere')}
                    </button>
                  </li>
                ))}
              </ul>
              {(account.data?.invoices.length ?? 0) > 1 && (
                <Button onClick={() => allocate.mutate({ oldest_first: true })}>{t('payments.oldestFirst')}</Button>
              )}
              <ErrorMessage error={allocate.error} />
            </section>
          )}

          {p.status !== 'saisi' && (
            <Button onClick={() => openPdf(`socle/payments/${id}/receipt`, { organisationId, establishmentId }).catch(setReceiptError)}>
              {t('payments.receipt')}
            </Button>
          )}
          <ErrorMessage error={receiptError} />
        </div>
      )}
    </AdminPage>
  )
}

/** Moyens de paiement de l'établissement : devise, compte comptable, règles (section 6.1). */
export function PaymentMethodsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const methods = useHereQuery<Method[]>('socle/payment-methods?all=1')
  const create = useOrgMutation<Method, Record<string, string>>((v) => ({
    path: 'socle/payment-methods',
    here: true,
    body: {
      code: v.code,
      name: v.name,
      kind: v.kind,
      currency: v.currency,
      accounting_account: v.accounting_account ?? '',
      comment_required: v.comment_required === 'on',
      max_amount: v.max_amount || null,
    },
  }))
  const toggle = useOrgMutation<Method, Method>((m) => ({
    path: `socle/payment-methods/${m.id}`,
    method: 'PATCH',
    here: true,
    body: { active: !m.active },
  }))
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.paymentMethods')} />
  return (
    <AdminPage title={t('menu.socle.paymentMethods')} loading={methods.isPending} error={methods.error}>
      <p className="text-sm text-neutral-600">{t('paymentMethods.intro')}</p>
      <ul className="divide-y">
        {methods.data?.map((m) => (
          <li key={m.id} className="flex items-center justify-between py-2">
            <span>
              <strong>{m.code}</strong> · {m.name} · {t(`paymentMethods.kinds.${m.kind}`)} · {m.currency}
              {m.needs_validation && ` · ${t('paymentMethods.validated')}`}
              {m.max_amount && ` · ${t('paymentMethods.cap', { value: Number(m.max_amount) })}`}
              {!m.active && ` · ${t('paymentMethods.inactive')}`}
            </span>
            <Button onClick={() => toggle.mutate(m)}>{t(m.active ? 'paymentMethods.disable' : 'paymentMethods.enable')}</Button>
          </li>
        ))}
      </ul>
      <ErrorMessage error={toggle.error} />
      <h2 className="text-lg font-medium">{t('paymentMethods.add')}</h2>
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('paymentMethods.add')}>
        <Field name="code" label={t('paymentMethods.code')} required />
        <Field name="name" label={t('paymentMethods.name')} required />
        <Select name="kind" label={t('paymentMethods.kind')}>
          {KINDS.map((k) => <option key={k} value={k}>{t(`paymentMethods.kinds.${k}`)}</option>)}
        </Select>
        <Field name="currency" label={t('paymentMethods.currency')} defaultValue="USD" required />
        <Field name="accounting_account" label={t('paymentMethods.account')} />
        <Field name="max_amount" type="number" min="0" step="0.01" label={t('paymentMethods.maxAmount')} />
        <label className="flex gap-2"><input type="checkbox" name="comment_required" /> {t('paymentMethods.commentRequired')}</label>
      </Form>
      <RegistersSection />
    </AdminPage>
  )
}

type RefundResult = components['schemas']['RefundResult']
type RefundRequest = components['schemas']['RefundRequest']

/** Contrepassation : le jour même, ou chèque revenu impayé (section 6.5). */
function ReverseForm({ payment }: { payment: Payment }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [key] = useState(() => crypto.randomUUID())
  const reverse = useOrgMutation<Payment, Record<string, string>>((v) => ({
    path: `socle/payments/${payment.id}/reverse`,
    here: true,
    headers: { 'Idempotency-Key': key },
    body: { reason: v.reason, unpaid_cheque: v.unpaid_cheque === 'on' },
  }))
  if (!open) return <Button variant="danger" onClick={() => setOpen(true)}>{t('operations.reverse')}</Button>
  return (
    <div className="space-y-2 rounded border border-red-300 p-3">
      <p className="text-sm">{t('operations.reverseInfo')}</p>
      <Form onSubmit={(v) => { if (window.confirm(t('operations.confirmReverse'))) reverse.mutate(v) }}
        pending={reverse.isPending} error={reverse.error} submit={t('operations.reverse')}>
        <Field name="reason" label={t('operations.reason')} required />
        {payment.method_kind === 'cheque' && (
          <label className="flex gap-2"><input type="checkbox" name="unpaid_cheque" /> {t('operations.unpaidCheque')}</label>
        )}
      </Form>
    </div>
  )
}

/** E52 Remboursement : sur la part libre, par le moyen d'origine ; au-delà du seuil, approbation. */
function RefundForm({ payment }: { payment: Payment }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState(() => crypto.randomUUID())
  const [pending, setPending] = useState(false)
  const refund = useOrgMutation<RefundResult, Record<string, string>>(
    (v) => ({
      path: `socle/payments/${payment.id}/refund`,
      here: true,
      headers: { 'Idempotency-Key': key },
      body: { amount: v.amount, reason: v.reason, reference: v.reference ?? '' },
    }),
    (result) => {
      setPending(result.status === 'en_attente')
      setKey(crypto.randomUUID())
      if (result.status === 'rembourse') setOpen(false)
    },
  )
  if (!open) return <Button onClick={() => setOpen(true)}>{t('operations.refund')}</Button>
  return (
    <div className="space-y-2 rounded border border-neutral-300 p-3">
      <p className="text-sm">{t('operations.refundInfo', { value: amount(payment.available, payment.currency) })}</p>
      <Form onSubmit={refund.mutate} pending={refund.isPending} error={refund.error} submit={t('operations.refund')}>
        <Field name="amount" type="number" min="0" step="0.01" max={payment.available} defaultValue={payment.available}
          label={t('payments.amountIn', { currency: payment.currency })} required />
        <Field name="reason" label={t('operations.reason')} required />
        <Field name="reference" label={t('operations.refundReference')} />
      </Form>
      {pending && <p role="status">{t('operations.pendingApproval')}</p>}
    </div>
  )
}

/** Demandes de remboursement au-delà du seuil : qui demande n'approuve jamais (A4). */
export function RefundRequestsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<RefundRequest[]>('socle/refund-requests')
  const decide = useOrgMutation<RefundRequest, { id: string; action: string }>(({ id, action }) => ({
    path: `socle/refund-requests/${id}/${action}`,
    here: true,
  }))
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.refunds')} />
  return (
    <AdminPage title={t('menu.socle.refunds')} loading={list.isPending} error={list.error}>
      {list.data?.length === 0 && <p>{t('approvals.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((r) => (
          <li key={r.id} className="space-y-1 py-2">
            <p>
              {amount(r.amount, r.currency)} · {r.customer_name} ·{' '}
              <Link className="underline" to={`/encaissements/${r.object_id}`}>{r.payment_number}</Link>
            </p>
            <p className="text-sm text-neutral-600">{r.reason}</p>
            <div className="flex gap-2">
              <Button variant="primary" onClick={() => decide.mutate({ id: r.id, action: 'approve' })}>{t('approvals.approve')}</Button>
              <Button variant="danger" onClick={() => decide.mutate({ id: r.id, action: 'refuse' })}>{t('approvals.refuse')}</Button>
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={decide.error} />
    </AdminPage>
  )
}

type CashRegister = components['schemas']['CashRegister']

/** Caisses de l'établissement : chacune a sa devise principale et ses devises acceptées (7.1). */
function RegistersSection() {
  const { t } = useTranslation()
  const registers = useHereQuery<CashRegister[]>('socle/cash-registers?all=1')
  const create = useOrgMutation<CashRegister, Record<string, string>>((v) => ({
    path: 'socle/cash-registers',
    here: true,
    body: {
      code: v.code,
      name: v.name,
      currency: v.currency,
      currencies: (v.currencies ?? '').split(',').map((c) => c.trim()).filter(Boolean),
    },
  }))
  const toggle = useOrgMutation<CashRegister, CashRegister>((r) => ({
    path: `socle/cash-registers/${r.id}`,
    method: 'PATCH',
    here: true,
    body: { active: !r.active },
  }))
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-medium">{t('cash.registers')}</h2>
      <ul className="divide-y">
        {registers.data?.map((r) => (
          <li key={r.id} className="flex items-center justify-between py-2">
            <span><strong>{r.code}</strong> · {r.name} · {r.currencies.join(', ')}{!r.active && ` · ${t('paymentMethods.inactive')}`}</span>
            <Button onClick={() => toggle.mutate(r)}>{t(r.active ? 'paymentMethods.disable' : 'paymentMethods.enable')}</Button>
          </li>
        ))}
      </ul>
      <ErrorMessage error={toggle.error} />
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('cash.addRegister')}>
        <Field name="code" label={t('paymentMethods.code')} required />
        <Field name="name" label={t('paymentMethods.name')} required />
        <Field name="currency" label={t('cash.mainCurrency')} defaultValue="USD" required />
        <Field name="currencies" label={t('cash.otherCurrencies')} placeholder="CDF" />
      </Form>
    </section>
  )
}

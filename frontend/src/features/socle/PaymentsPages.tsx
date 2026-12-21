import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, openPdf } from './billing'
import { PaymentForm } from './PaymentForm'

type Row = components['schemas']['PaymentRow']
type Payment = components['schemas']['Payment']
type Method = components['schemas']['PaymentMethod']
type Account = components['schemas']['Account']
type Page = { count: number; next: string | null; results: Row[] }

const STATUSES = ['saisi', 'valide', 'partiellement_affecte', 'affecte', 'contrepasse', 'rembourse']
const KINDS = ['carte', 'virement', 'cheque', 'mobile_money', 'especes']

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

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
    <AdminPage title={t('menu.socle.payments')} loading={list.isPending} error={list.error}>
      {canHere('payment.create') && (
        <Button onClick={() => setCreating(!creating)}>{t(creating ? 'common.cancel' : 'payments.new')}</Button>
      )}
      {creating && <PaymentForm onDone={(payment) => navigate(`/encaissements/${payment.id}`)} />}
      <div className="grid grid-cols-2 gap-2">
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
            <Link to={`/encaissements/${row.id}`} className="underline">{row.number}</Link>
            {' '}· {row.customer_name} · {amount(row.amount, row.currency)} · {row.method_name}
            <span className="block text-sm text-neutral-600">
              {t(`payments.statuses.${row.status}`)} · {new Date(row.received_at).toLocaleString('fr-FR')}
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
                  {a.invoice_currency !== p.currency && ` → ${amount(a.invoice_amount, a.invoice_currency)}`}
                </li>
              ))}
            </ul>
          </section>

          {p.status === 'saisi' && canHere('payment.create') && (
            <div className="space-y-2">
              <p className="text-sm">{t('payments.toValidate')}</p>
              <Button onClick={() => validate.mutate()} disabled={validate.isPending}>{t('payments.validate')}</Button>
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
    </AdminPage>
  )
}

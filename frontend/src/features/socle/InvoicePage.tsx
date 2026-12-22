import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect } from '@/features/admin/shared'
import { amount, openPdf } from './billing'
import { CreditNoteSection } from './CreditNoteForm'
import { LinesEditor, type EditableLine } from './LinesEditor'
import { PaymentForm } from './PaymentForm'
import { SplitSection } from './SplitSection'

type Invoice = components['schemas']['Invoice']

/** E46 : facture ; brouillon modifiable, puis émise et figée (spécifications 5.2 et 5.3). */
export function InvoicePage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const invoice = useHereQuery<Invoice>(`socle/invoices/${id}`)
  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.invoices')} back="/factures">
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  return (
    <AdminPage
      title={invoice.data ? invoice.data.number || t('invoices.draft') : t('menu.socle.invoices')}
      back="/factures"
      loading={invoice.isPending}
      error={invoice.error}
    >
      {invoice.data && <Sheet key={invoice.data.version} invoice={invoice.data} />}
    </AdminPage>
  )
}

function Sheet({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const draft = invoice.status === 'brouillon'
  const [lines, setLines] = useState<EditableLine[]>(
    invoice.lines.map((l) => ({
      label: l.label,
      quantity: l.quantity,
      unit_price: l.unit_price,
      family: l.family ?? '',
      discount_percent: Number(l.discount_percent) ? l.discount_percent : undefined,
    })),
  )
  const [pdfError, setPdfError] = useState<unknown>(null)
  const path = `socle/invoices/${invoice.id}`
  const save = useOrgMutation<Invoice, Record<string, unknown>>((changes) => ({
    path,
    method: 'PATCH',
    body: { ...changes, version: invoice.version },
    here: true,
  }))
  const issue = useOrgMutation<Invoice, Record<string, string>>((values) => ({
    path: `${path}/issue`,
    body: values.issue_date ? values : {},
    here: true,
  }))
  const approval = useOrgMutation<unknown, void>(() => ({ path: `${path}/approval`, here: true }))
  const remove = useOrgMutation<void, void>(
    () => ({ path, method: 'DELETE', here: true }),
    () => navigate('/factures'),
  )
  const needsApproval = issue.error instanceof ApiError && issue.error.code === 'REMISE_AU_DELA_PLAFOND'
  const currency = invoice.currency
  const taxes = new Map<string, number>()
  invoice.lines.forEach((l) => l.taxes.forEach((tax) => taxes.set(tax.tax_name, (taxes.get(tax.tax_name) ?? 0) + Number(tax.amount))))

  return (
    <div className="space-y-5">
      <p>
        <strong>{t(`invoices.statuses.${invoice.status}`)}</strong> · {invoice.customer_name}
        {invoice.issue_date && ` · ${t('invoices.issuedOn', { date: invoice.issue_date })}`}
        {invoice.due_date && ` · ${t('invoices.dueOn', { date: invoice.due_date })}`}
        {invoice.overdue && <strong className="text-red-700"> · {t('invoices.overdue')}</strong>}
      </p>
      {invoice.backdate_reason && <p className="text-sm">{t('invoices.backdated', { reason: invoice.backdate_reason })}</p>}
      {invoice.certification_status && invoice.certification_status !== 'non_requise' && (
        <Certification invoice={invoice} canRetry={canHere('invoice.issue')} />
      )}
      {invoice.kind === 'avoir' && invoice.original_invoice_id && (
        <p>
          {t('creditNotes.on')}{' '}
          <Link className="underline" to={`/factures/${invoice.original_invoice_id}`}>{invoice.original_number}</Link>
          {' '}· {t('creditNotes.reasonIs', { reason: invoice.reason })}
        </p>
      )}

      {draft && canHere('invoice.create') ? (
        <section className="space-y-2">
          <LanguageSelect label={t('invoices.language')} value={invoice.language} disabled={save.isPending}
            onChange={(e) => save.mutate({ language: e.target.value, lines: lines.filter((l) => l.label.trim()) })} />
          <LinesEditor lines={lines} onChange={setLines} />
          <Button disabled={save.isPending} onClick={() => save.mutate({ lines: lines.filter((l) => l.label.trim()) })}>
            {t('invoices.saveDraft')}
          </Button>
          <ErrorMessage error={save.error} />
        </section>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left">
              <th>{t('invoices.label')}</th><th>{t('taxes.quantity')}</th><th>{t('taxes.unitPrice')}</th><th>{t('taxes.totalHt')}</th>
            </tr>
          </thead>
          <tbody>
            {invoice.lines.map((l) => (
              <tr key={l.position} className="border-t">
                <td>{l.label}</td><td>{Number(l.quantity)}</td><td>{amount(l.unit_price, currency)}</td><td>{amount(l.total_ht, currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <table className="text-sm">
        <tbody>
          <tr><td className="pr-4">{t('taxes.totalHt')}</td><td>{amount(invoice.total_ht, currency)}</td></tr>
          {[...taxes.entries()].map(([name, value]) => (
            <tr key={name}><td className="pr-4">{name}</td><td>{amount(value, currency)}</td></tr>
          ))}
          <tr className="font-medium"><td className="pr-4">{t('taxes.total')}</td><td>{amount(invoice.total, currency)}</td></tr>
          {invoice.main_currency && invoice.main_currency !== currency && invoice.exchange_rate && (
            <tr><td className="pr-4">{t('invoices.counterValue', { currency: invoice.main_currency })}</td>
              <td>{amount(Number(invoice.total) * Number(invoice.exchange_rate), invoice.main_currency)}</td></tr>
          )}
          {!draft && invoice.kind === 'facture' && (
            <>
              {Number(invoice.credited) > 0 && (
                <tr><td className="pr-4">{t('creditNotes.credited')}</td><td>{amount(invoice.credited, currency)}</td></tr>
              )}
              <tr><td className="pr-4">{t('invoices.paid')}</td><td>{amount(invoice.paid, currency)}</td></tr>
              <tr className="font-medium"><td className="pr-4">{t('invoices.balanceDue')}</td><td>{amount(invoice.balance_due, currency)}</td></tr>
            </>
          )}
        </tbody>
      </table>

      {Number(invoice.balance_due) > 0 && canHere('payment.create') && <Settle invoice={invoice} />}
      {invoice.kind === 'facture' && !draft && (
        <CreditNoteSection invoice={invoice} canCredit={canHere('credit_note.create')} />
      )}

      {draft && canHere('invoice.issue') && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('invoices.issue')}</h2>
          {Number(invoice.discount_needed) > 0 && (
            <p className="text-sm">{t('invoices.discountInfo', { value: invoice.discount_needed, approval: invoice.approval ? t(`invoices.approvals.${invoice.approval}`) : '—' })}</p>
          )}
          <Form
            onSubmit={(values) => { if (window.confirm(t('invoices.confirmIssue'))) issue.mutate(values) }}
            pending={issue.isPending}
            error={needsApproval ? null : issue.error}
            submit={t('invoices.issueNow')}
          >
            {canHere('invoice.backdate') && (
              <>
                <Field name="issue_date" type="date" label={t('invoices.backdate')} />
                <Field name="backdate_reason" label={t('invoices.backdateReason')} />
              </>
            )}
          </Form>
          {needsApproval && (
            <div role="alert" className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3">
              <p>{(issue.error as ApiError).message}</p>
              {approval.isSuccess ? <p>{t('invoices.approvalSent')}</p> : (
                <Button variant="primary" onClick={() => approval.mutate()}>{t('invoices.requestApproval')}</Button>
              )}
              <ErrorMessage error={approval.error} />
            </div>
          )}
        </section>
      )}

      {draft && canHere('invoice.issue') && invoice.lines.length > 0 && <SplitSection invoice={invoice} />}
      {invoice.group && (
        <section className="text-sm">
          <p>{t('split.partOf', {
            part: invoice.part_number,
            count: invoice.group.parts.length,
            total: amount(invoice.group.original_total, invoice.group.currency),
          })}</p>
          {invoice.group.parts.map((p) => (
            <p key={p.id}>
              {p.part_number}. {p.id === invoice.id ? <strong>{p.number}</strong> : <Link className="underline" to={`/factures/${p.id}`}>{p.number}</Link>}
              {' '}· {p.customer_name} · {amount(p.total, invoice.group!.currency)}
            </p>
          ))}
        </section>
      )}

      <div className="flex flex-wrap gap-2">
        {!draft && (
          <Button
            disabled={invoice.pdf_status !== 'pret'}
            onClick={() => openPdf(`${path}/pdf`, { organisationId, establishmentId }).catch(setPdfError)}
          >
            {invoice.pdf_status === 'pret' ? t('invoices.pdf') : t('invoices.pdfPending')}
          </Button>
        )}
        {draft && canHere('invoice.create') && (
          <Button variant="danger" onClick={() => { if (window.confirm(t('invoices.confirmDelete'))) remove.mutate() }}>
            {t('invoices.deleteDraft')}
          </Button>
        )}
      </div>
      <ErrorMessage error={pdfError ?? remove.error} />

      {!draft && canHere('invoice.create') && (
        <Form onSubmit={(values) => save.mutate({ internal_notes: values.internal_notes })} pending={save.isPending}
          error={save.error} submit={t('profile.save')}>
          <Field name="internal_notes" label={t('invoices.internalNotes')} defaultValue={invoice.internal_notes} />
        </Form>
      )}
    </div>
  )
}

/** Régler la facture : affecter un crédit existant (acompte) ou encaisser (section 6.3). */
function Settle({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const [paying, setPaying] = useState(false)
  const account = useHereQuery<components['schemas']['Account']>(`socle/customers/${invoice.customer_id}/account`)
  const allocate = useOrgMutation<unknown, string>((paymentId) => ({
    path: `socle/payments/${paymentId}/allocations`,
    body: { allocations: [{ invoice_id: invoice.id }] },
    here: true,
  }))
  const credits = account.data?.credits ?? []
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('invoices.settle')}</h2>
      {credits.length > 0 && (
        <div className="space-y-1 rounded border border-emerald-300 bg-emerald-50 p-3 text-sm">
          <p>{t('invoices.creditsAvailable')}</p>
          {credits.map((c) => (
            <p key={c.payment_id}>
              {c.number} · {amount(c.available, c.currency)}
              {c.origin_id && ` · ${t('payments.depositFor')} ${c.origin_id}`}{' '}
              <button type="button" className="underline" onClick={() => allocate.mutate(c.payment_id)}>
                {t('payments.allocateHere')}
              </button>
            </p>
          ))}
          <ErrorMessage error={allocate.error} />
        </div>
      )}
      <Button variant="primary" onClick={() => setPaying(!paying)}>{t(paying ? 'common.cancel' : 'invoices.collect')}</Button>
      {paying && (
        <PaymentForm
          customer={{ id: invoice.customer_id, name: invoice.customer_name }}
          invoiceId={invoice.id}
          amount={invoice.balance_due}
          onDone={() => setPaying(false)}
        />
      )}
    </section>
  )
}

/** RG-FAC-13 : la pièce ne part chez le client qu'après certification ; un échec se relance. */
function Certification({ invoice, canRetry }: { invoice: Invoice; canRetry: boolean }) {
  const { t } = useTranslation()
  const retry = useOrgMutation<Invoice, void>(() => ({ path: `socle/invoices/${invoice.id}/certify`, here: true }))
  const failed = invoice.certification_status === 'echec'
  return (
    <div className={failed ? 'space-y-2 rounded border border-red-300 bg-red-50 p-3' : 'text-sm'}>
      <p>
        {t(`certification.statuses.${invoice.certification_status}`)}
        {invoice.certification_id && ` · ${t('certification.id', { id: invoice.certification_id })}`}
      </p>
      {failed && canRetry && <Button onClick={() => retry.mutate()}>{t('certification.retry')}</Button>}
      <ErrorMessage error={retry.error} />
    </div>
  )
}

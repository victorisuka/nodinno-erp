import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { amount } from './billing'

type Invoice = components['schemas']['Invoice']

/** E48 Avoir : lignes et quantités à créditer, motif obligatoire (section 5.6). */
export function CreditNoteSection({ invoice, canCredit }: { invoice: Invoice; canCredit: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const remaining = (l: Invoice['lines'][number]) => Number(l.quantity) - Number(l.credited_quantity)
  const [quantities, setQuantities] = useState<Record<string, string>>({})
  const [reason, setReason] = useState('')
  const issue = useOrgMutation<Invoice, { full: boolean }>(
    ({ full }) => ({
      path: `socle/invoices/${invoice.id}/credit-notes`,
      here: true,
      body: full
        ? { reason }
        : {
            reason,
            lines: Object.entries(quantities)
              .filter(([, q]) => Number(q) > 0)
              .map(([line_id, quantity]) => ({ line_id, quantity })),
          },
    }),
    (note) => navigate(`/factures/${note.id}`),
  )
  const creditable = ['emise', 'partiellement_reglee', 'soldee'].includes(invoice.status ?? '')
  return (
    <section className="space-y-2">
      {invoice.credit_notes.length > 0 && (
        <>
          <h2 className="text-lg font-medium">{t('creditNotes.title')}</h2>
          <ul className="text-sm">
            {invoice.credit_notes.map((note) => (
              <li key={note.id}>
                <Link className="underline" to={`/factures/${note.id}`}>{note.number}</Link>
                {' '}· {amount(note.total, invoice.currency)} · {note.reason}
              </li>
            ))}
          </ul>
        </>
      )}
      {canCredit && creditable && (
        <>
          <Button onClick={() => setOpen(!open)}>{t(open ? 'common.cancel' : 'creditNotes.new')}</Button>
          {open && (
            <div className="space-y-3 rounded border border-neutral-300 p-3">
              <p className="text-sm">{t(invoice.status === 'soldee' || Number(invoice.paid) > 0 ? 'creditNotes.paidInfo' : 'creditNotes.info')}</p>
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left"><th>{t('invoices.label')}</th><th>{t('creditNotes.remaining')}</th><th>{t('creditNotes.toCredit')}</th></tr>
                </thead>
                <tbody>
                  {invoice.lines.map((l) => (
                    <tr key={l.id} className="border-t">
                      <td>{l.label}</td>
                      <td>{remaining(l)}</td>
                      <td>
                        <input aria-label={t('creditNotes.toCredit')} type="number" min={0} max={remaining(l)} step="0.0001"
                          disabled={remaining(l) <= 0} value={quantities[l.id] ?? ''}
                          onChange={(e) => setQuantities({ ...quantities, [l.id]: e.target.value })}
                          className="w-28 rounded border border-neutral-400 px-2 py-1" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <Field label={t('creditNotes.reason')} value={reason} onChange={(e) => setReason(e.target.value)} required />
              <ErrorMessage error={issue.error} />
              <div className="flex flex-wrap gap-2">
                <Button disabled={!reason.trim() || issue.isPending}
                  onClick={() => { if (window.confirm(t('creditNotes.confirm'))) issue.mutate({ full: false }) }}>
                  {t('creditNotes.issue')}
                </Button>
                <Button className="bg-red-800" disabled={!reason.trim() || issue.isPending}
                  onClick={() => { if (window.confirm(t('creditNotes.confirmFull'))) issue.mutate({ full: true }) }}>
                  {t('creditNotes.full')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  )
}

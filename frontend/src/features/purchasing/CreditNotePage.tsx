import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, plain } from '@/features/inventory/model'
import { amount, download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { NOTE_TONES, optional, type CreditNote, type Invoice } from './model'

const LIST = '/retours-fournisseurs?tab=notes'
const key = (kind: string, return_id?: string | null) => `${kind}|${return_id ?? ''}`

/** Saisie d'un avoir reçu : il porte toujours sur une facture (Achats, 9.2). */
export function NewCreditNotePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params] = useSearchParams()
  const id = params.get('invoice') ?? ''
  const invoice = useHereQuery<Invoice>(`purchasing/invoices/${id}`, !!id)
  const title = t('purchasing.credits.new')
  if (!establishmentId) return <AdminPage title={title} back={LIST}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  if (!id) return <AdminPage title={title} back={LIST}><p>{t('purchasing.credits.otherHelp')}</p></AdminPage>
  return (
    <AdminPage title={title} back={`/factures-fournisseurs/${id}`} loading={invoice.isPending} error={invoice.error}
      subtitle={invoice.data && `${invoice.data.supplier_name} · ${t('purchasing.credits.onInvoice', { number: invoice.data.supplier_number })}`}>
      {invoice.data && <Editor invoice={invoice.data} first={key(params.get('kind') ?? '', params.get('return'))} />}
    </AdminPage>
  )
}

export function CreditNotePage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const found = useHereQuery<CreditNote>(`purchasing/credit-notes/${id}`)
  const refusal = (useLocation().state as { refusal?: string } | null)?.refusal
  const note = found.data
  const title = t('purchasing.credits.title')
  if (!establishmentId) return <AdminPage title={title} back={LIST}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={note?.supplier_number ?? title} back={LIST} loading={found.isPending} error={found.error}
      subtitle={note && <>{note.supplier_name} · <Badge tone={NOTE_TONES[note.status]}>{t(`purchasing.credits.statuses.${note.status}`)}</Badge></>}>
      {note && (editing ? <Editor note={note} onDone={() => setEditing(false)} /> : (
        <>
          {refusal && !note.file_type && <p role="alert" className="rounded border border-red-300 bg-red-50 p-3">{refusal}</p>}
          <Sheet note={note} onEdit={() => setEditing(true)} />
        </>
      ))}
    </AdminPage>
  )
}

function Editor({ invoice, note, first = '', onDone }: { invoice?: Invoice; note?: CreditNote; first?: string; onDone?: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { organisationId, establishmentId } = useOrganisation()
  const context = { organisationId, establishmentId }
  const currency = note?.currency ?? invoice?.currency ?? ''
  const waiting = invoice?.expected_credits.filter((e) => Number(e.left) > 0) ?? []
  const left = (chosen: string) => plain(waiting.find((e) => key(e.kind, e.return_id) === chosen)?.left)
  const start = waiting.some((e) => key(e.kind, e.return_id) === first) ? first : waiting.length ? key(waiting[0].kind, waiting[0].return_id) : key('autre')
  const [source, setSource] = useState(start)
  const [head, setHead] = useState({
    supplier_number: note?.supplier_number ?? '', credited_on: note?.credited_on ?? '', total: note ? plain(note.total) : left(start), total_tax: plain(note?.total_tax ?? '0'), note: note?.note ?? '',
  })
  const [file, setFile] = useState<File | null>(null)
  const save = useMutation({
    mutationFn: async () => {
      const [kind, return_id] = source.split('|')
      const body = { ...head, total: optional(head.total), total_tax: optional(head.total_tax) ?? '0' }
      let made = note
        ? await request<CreditNote>(`purchasing/credit-notes/${note.id}`, { method: 'PATCH', ...context, body: { ...body, version: note.version } })
        : await request<CreditNote>('purchasing/credit-notes', { method: 'POST', ...context, body: { ...body, invoice_id: invoice?.id, kind, return_id: return_id || null } })
      // L'avoir est enregistré : un document refusé se lit sur sa fiche, sans rien perdre.
      try {
        if (file) {
          const form = new FormData()
          form.append('file', file)
          made = await upload<CreditNote>(`purchasing/credit-notes/${made.id}/file`, context, form)
        }
      } catch (error) {
        return { made, refusal: error instanceof ApiError ? error.message : t('purchasing.credits.fileNotSent') }
      }
      return { made, refusal: '' }
    },
    onSuccess: async ({ made, refusal }) => {
      navigate(`/retours-fournisseurs/avoirs/${made.id}`, { replace: true, state: { refusal } })
      onDone?.()
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    },
  })
  const fill = (values: Partial<typeof head>) => { if (save.error) save.reset(); setHead({ ...head, ...values }) }
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <p>{t('purchasing.credits.help')}</p>
      <div className="form-grid">
        {invoice && (
          <Select label={t('purchasing.credits.why')} value={source} onChange={(e) => { setSource(e.target.value); fill({ total: left(e.target.value) }) }}>
            {waiting.map((e) => <option key={key(e.kind, e.return_id)} value={key(e.kind, e.return_id)}>{e.return_number ? t('purchasing.credits.forReturn', { number: e.return_number }) : t(`purchasing.credits.kinds.${e.kind}`)} ({amount(e.left, currency)})</option>)}
            <option value={key('autre')}>{t('purchasing.credits.kinds.autre')}</option>
          </Select>
        )}
        <Field label={t('purchasing.credits.number')} value={head.supplier_number} maxLength={60} required onChange={(e) => fill({ supplier_number: e.target.value })} />
        <Field type="date" label={t('purchasing.credits.date')} value={head.credited_on} required onChange={(e) => fill({ credited_on: e.target.value })} />
        <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.invoices.total', { currency })} value={head.total} required onChange={(e) => fill({ total: e.target.value })} />
        <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.invoices.totalTax', { currency })} value={head.total_tax} onChange={(e) => fill({ total_tax: e.target.value })} />
        <Field type="file" accept="image/jpeg,image/png,application/pdf" label={t(note?.file_type ? 'purchasing.credits.replaceDocument' : 'purchasing.credits.document')} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <Field label={t('purchasing.invoices.note')} value={head.note} maxLength={1000} onChange={(e) => fill({ note: e.target.value })} />
      </div>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending}>{t('purchasing.save')}</Button>
        {onDone && <Button onClick={onDone}>{t('common.cancel')}</Button>}
      </div>
    </form>
  )
}

function Sheet({ note, onEdit }: { note: CreditNote; onEdit: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [failure, setFailure] = useState<unknown>(null)
  const path = `purchasing/credit-notes/${note.id}`
  const approve = useOrgMutation<CreditNote>(() => ({ path: `${path}/approve`, here: true, body: { version: note.version } }))
  const erase = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate(LIST))
  const busy = approve.isPending || erase.isPending
  const open = note.status === 'saisi'
  const creates = open && canHere('supplier_invoice.create')
  const why = note.return_id ? t('purchasing.credits.forReturn', { number: note.return_number }) : t(`purchasing.credits.kinds.${note.kind}`)
  const facts = [
    [t('purchasing.invoices.totalLabel'), amount(note.total, note.currency)],
    [t('purchasing.invoices.taxLabel'), Number(note.total_tax) > 0 && amount(note.total_tax, note.currency)],
    [t('purchasing.credits.date'), showDates(note.credited_on)],
    [t('purchasing.credits.invoice'), <Link key="i" className="underline" to={`/factures-fournisseurs/${note.invoice_id}`}>{note.invoice_number}</Link>],
    [t('purchasing.credits.why'), note.return_id && canHere('supplier_return.view') ? <Link key="r" className="underline" to={`/retours-fournisseurs/${note.return_id}`}>{why}</Link> : why],
    [t('purchasing.credits.enteredBy'), note.entered_by],
    [t('purchasing.credits.approvedBy'), note.approved_at && note.approved_by],
    [t('purchasing.invoices.note'), note.note],
  ].filter(([, value]) => value)
  return (
    <section className="space-y-4">
      {open && <p>{t('purchasing.credits.checkHelp')}</p>}
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2">{facts.map(([name, value]) => <div key={String(name)}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}</dl>
      <div className="flex flex-wrap gap-2">
        {open && canHere('supplier_invoice.approve') && <Button variant="primary" disabled={busy} onClick={() => window.confirm(t('purchasing.credits.confirmApprove')) && approve.mutate(undefined)}>{t('purchasing.credits.approve')}</Button>}
        {note.file_type ? <Button onClick={() => { setFailure(null); download(`${path}/file`, { organisationId, establishmentId }).catch(setFailure) }}>{t('purchasing.credits.open')}</Button> : null}
        {creates && <Button disabled={busy} onClick={onEdit}>{t('purchasing.edit')}</Button>}
        {creates && <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.credits.confirmDelete')) && erase.mutate(undefined)}>{t('purchasing.invoices.delete')}</Button>}
      </div>
      {!note.file_type && <p className="text-sm text-neutral-600">{t('purchasing.credits.noDocument')}</p>}
      <ErrorMessage error={failure ?? approve.error ?? erase.error} />
    </section>
  )
}

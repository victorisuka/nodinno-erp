import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { amount, openPdf } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { OUTCOMES, REFUSALS, RETURN_TONES, creditPath, optional, type SupplierReturn } from './model'

type Offered = SupplierReturn['offered'][number]
type Row = { quantity: string; by_stock_unit: boolean; reason: string; warehouse_id: string }
const LIST = '/retours-fournisseurs'

/** Un retour, de sa préparation au bon signé par le livreur (Achats, 9.1). */
export function ReturnPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere, organisationId } = useOrganisation()
  const [error, setError] = useState<unknown>(null)
  const found = useHereQuery<SupplierReturn>(`purchasing/returns/${id}`)
  const r = found.data
  const title = t('menu.purchasing.returns')
  if (!establishmentId) return <AdminPage title={title} back={LIST}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const creates = canHere('supplier_return.create')
  return (
    <AdminPage title={r ? r.number || t('purchasing.returns.draft') : title} back={LIST} loading={found.isPending} error={found.error}
      subtitle={r && <>{r.supplier_name} · {canHere('goods_receipt.view') ? <Link className="underline" to={`/receptions/${r.receipt_id}`}>{r.receipt_number}</Link> : r.receipt_number} · <Badge tone={RETURN_TONES[r.status]}>{t(`purchasing.returns.statuses.${r.status}`)}</Badge></>}>
      {r && (
        <>
          {r.number && (
            <div className="space-y-2">
              <Button onClick={() => { setError(null); openPdf(`purchasing/returns/${r.id}/pdf`, { organisationId, establishmentId }).catch(setError) }}>{t('purchasing.returns.pdf')}</Button>
              <ErrorMessage error={error} />
            </div>
          )}
          {r.status === 'brouillon' && creates ? <Editor key={r.id} found={r} /> : <Sheet found={r} />}
          {r.status === 'valide' && creates && !r.has_credit_note && <Reverse found={r} />}
        </>
      )}
    </AdminPage>
  )
}

function Editor({ found: r }: { found: SupplierReturn }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const path = `purchasing/returns/${r.id}`
  const [head, setHead] = useState({ returned_on: r.returned_on, outcome: r.outcome as string, note: r.note })
  const [rows, setRows] = useState<Record<string, Row>>(() => Object.fromEntries(r.offered.map((o) => {
    const line = r.lines.find((l) => l.receipt_line_id === o.receipt_line_id)
    return [o.receipt_line_id, { quantity: plain(line?.quantity), by_stock_unit: line?.by_stock_unit ?? false, reason: line?.reason ?? '', warehouse_id: line?.warehouse_id ?? o.warehouse_id }]
  })))
  // Version de ce qui est à l'écran : une saisie faite ailleurs entre-temps se verra à l'enregistrement.
  const [version, setVersion] = useState(r.version)
  const [saved, setSaved] = useState(false)
  const save = useOrgMutation<SupplierReturn>(() => ({
    path, method: 'PATCH', here: true,
    body: {
      ...head, version,
      lines: Object.entries(rows).filter(([, row]) => optional(row.quantity)).map(([receipt_line_id, row]) => ({ receipt_line_id, ...row, quantity: optional(row.quantity) })),
    },
  }), (made) => setVersion(made.version))
  const validate = useOrgMutation<SupplierReturn, number>((current) => ({ path: `${path}/validate`, here: true, body: { version: current } }))
  const drop = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate(LIST))
  const busy = save.isPending || validate.isPending || drop.isPending
  const touched = () => { setSaved(false); if (validate.error) validate.reset() }
  const fill = (values: Partial<typeof head>) => { touched(); setHead({ ...head, ...values }) }
  const change = (id: string, values: Partial<Row>) => { touched(); setRows({ ...rows, [id]: { ...rows[id], ...values } }) }
  // Les erreurs restent dans chaque demande, qui les montre.
  const store = () => save.mutateAsync(undefined).then(() => setSaved(true), () => undefined)
  const finish = () => save.mutateAsync(undefined).then((made) => validate.mutateAsync(made.version)).catch(() => undefined)
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); void finish() }}>
      <section className="space-y-4">
        <CardTitle>{t('purchasing.returns.lines')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('purchasing.returns.linesHelp')}</p>
        {r.offered.length === 0 && <p role="status">{t('purchasing.returns.nothingLeft')}</p>}
        <ul className="divide-y">
          {r.offered.map((o) => rows[o.receipt_line_id] && <Line key={o.receipt_line_id} line={o} row={rows[o.receipt_line_id]} onChange={(values) => change(o.receipt_line_id, values)} />)}
        </ul>
      </section>
      <fieldset className="space-y-2">
        <legend className="font-semibold">{t('purchasing.returns.outcome')}</legend>
        {OUTCOMES.map((o) => (
          <label key={o} className="flex gap-2">
            <input type="radio" name="outcome" checked={head.outcome === o} onChange={() => fill({ outcome: o })} />
            <span>{t(`purchasing.returns.outcomes.${o}`)} <span className="block text-sm text-neutral-600">{t(`purchasing.returns.outcomeHelp.${o}`)}</span></span>
          </label>
        ))}
      </fieldset>
      <div className="form-grid">
        <Field type="date" label={t('purchasing.returns.returnedOn')} value={head.returned_on} required onChange={(e) => fill({ returned_on: e.target.value })} />
        <Field label={t('purchasing.returns.note')} value={head.note} maxLength={300} onChange={(e) => fill({ note: e.target.value })} />
      </div>
      <div className="space-y-3">
        <p className="text-sm text-neutral-600">{t('purchasing.returns.validateHelp')}</p>
        <ErrorMessage error={save.error ?? validate.error ?? drop.error} />
        {saved && <p role="status">{t('purchasing.returns.saved')}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" disabled={busy}>{t('purchasing.returns.validate')}</Button>
          <Button disabled={busy} onClick={() => void store()}>{t('purchasing.receipts.save')}</Button>
          <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.returns.confirmDrop')) && drop.mutate(undefined)}>{t('purchasing.returns.drop')}</Button>
        </div>
      </div>
    </form>
  )
}

function Line({ line: o, row, onChange }: { line: Offered; row: Row; onChange: (values: Partial<Row>) => void }) {
  const { t } = useTranslation()
  const stockUnit = t(`inventory.units.${o.stock_unit}`)
  const packed = Number(o.factor) !== 1
  const unit = o.unit || stockUnit
  // Le dépôt de la réception reste proposé même vide : le refus du serveur dira ce qui manque.
  const home = o.stocks.some((s) => s.id === row.warehouse_id)
  const present = o.stocks.find((s) => s.id === row.warehouse_id)?.quantity ?? '0'
  const wanted = Number(optional(row.quantity) ?? 0) > 0
  return (
    <li className="space-y-3 py-4">
      <div>
        <p><strong>{o.label}</strong></p>
        <p className="text-sm text-neutral-600">
          {[t('purchasing.returns.left', { quantity: quantity(o.left, unit) }), packed && t('purchasing.pack', { unit, factor: quantity(o.factor, stockUnit) }), o.lot && t('purchasing.receipts.lotNumber', { lot: o.lot }), o.expires_on && t('purchasing.receipts.expires', { date: showDates(o.expires_on) }), t('purchasing.returns.present', { quantity: quantity(present, stockUnit) })].filter(Boolean).join(' · ')}
        </p>
      </div>
      <div className="form-grid">
        <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.returns.quantity', { name: o.label, unit: row.by_stock_unit ? stockUnit : unit })} value={row.quantity} onChange={(e) => onChange({ quantity: e.target.value })} />
        {wanted && (
          <Select label={t('purchasing.returns.reason', { name: o.label })} value={row.reason} required onChange={(e) => onChange({ reason: e.target.value })}>
            <option value="">{t('purchasing.choose')}</option>
            {REFUSALS.map((reason) => <option key={reason} value={reason}>{t(`purchasing.receipts.refusals.${reason}`)}</option>)}
          </Select>
        )}
        {(o.stocks.length > 1 || !home) && o.stocks.length > 0 && (
          <Select label={t('purchasing.returns.place', { name: o.label })} value={row.warehouse_id} onChange={(e) => onChange({ warehouse_id: e.target.value })}>
            {!home && <option value={row.warehouse_id}>{t('purchasing.returns.emptyPlace')}</option>}
            {o.stocks.map((s) => <option key={s.id} value={s.id}>{s.name} ({quantity(s.quantity, stockUnit)})</option>)}
          </Select>
        )}
      </div>
      {packed && <label className="flex gap-2 text-sm"><input type="checkbox" checked={row.by_stock_unit} onChange={(e) => onChange({ by_stock_unit: e.target.checked, quantity: '' })} /> {t('purchasing.receipts.countIn', { unit: stockUnit })}</label>}
    </li>
  )
}

function Sheet({ found: r }: { found: SupplierReturn }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
  const facts = [
    [t('purchasing.returns.returnedOn'), showDates(r.returned_on)],
    [t('purchasing.returns.outcome'), t(`purchasing.returns.outcomes.${r.outcome}`)],
    [t('purchasing.returns.order'), canHere('purchase_order.view') ? <Link className="underline" to={`/commandes-achat/${r.order_id}`}>{r.order_number}</Link> : r.order_number],
    [t('purchasing.receipts.deliveryNote'), r.delivery_note],
    [t('purchasing.returns.note'), r.note],
    [t('purchasing.returns.validatedBy'), r.validated_at && `${r.validated_by}, ${moment(r.validated_at)}`],
    [t('purchasing.returns.reversedBy'), r.reversed_at && `${r.reversed_by}, ${moment(r.reversed_at)}`],
    [t('purchasing.orders.reason'), r.reversal_reason],
  ].filter(([, value]) => value)
  return (
    <>
      <section className="space-y-4">
        <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          {facts.map(([name, value]) => <div key={String(name)}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
        </dl>
        {r.lines.length === 0 && <p>{t('purchasing.returns.empty')}</p>}
        <ul className="divide-y">
          {r.lines.map((l) => (
            <li key={l.receipt_line_id} className="py-3">
              <p><strong>{l.label}</strong> · {quantity(l.quantity, l.unit || t(`inventory.units.${l.stock_unit}`))}</p>
              <p className="text-sm text-neutral-600">{[l.reason && t(`purchasing.receipts.refusals.${l.reason}`), l.warehouse_name, l.lot && t('purchasing.receipts.lotNumber', { lot: l.lot })].filter(Boolean).join(' · ')}</p>
            </li>
          ))}
        </ul>
        {r.value !== null && <p className="text-right"><strong className="tabular-nums">{t('purchasing.returns.total', { value: amount(r.value, r.base_currency) })}</strong></p>}
      </section>
      {r.status === 'valide' && (
        <section className="space-y-3">
          <CardTitle>{t('purchasing.returns.credits')}</CardTitle>
          {r.credits.length === 0 && <p>{t(r.outcome === 'remplacement' ? 'purchasing.returns.replacementAwaited' : 'purchasing.returns.noCredit')}</p>}
          <ul className="divide-y">
            {r.credits.map((c) => (
              <li key={c.invoice_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div>
                  <p>{canHere('supplier_invoice.view') ? <Link className="underline" to={`/factures-fournisseurs/${c.invoice_id}`}>{t('purchasing.invoices.documentOf', { number: c.invoice_number })}</Link> : t('purchasing.invoices.documentOf', { number: c.invoice_number })}</p>
                  {c.amount !== null && c.left !== null && <p className="text-sm text-neutral-600">{Number(c.left) > 0 ? t('purchasing.credits.leftOf', { left: amount(c.left, c.currency), total: amount(c.amount, c.currency) }) : t('purchasing.credits.complete', { total: amount(c.amount, c.currency) })}</p>}
                </div>
                {canHere('supplier_invoice.create') && Number(c.left ?? 1) > 0 && <LinkButton to={creditPath({ invoice_id: c.invoice_id, kind: 'retour', return_id: r.id })}>{t('purchasing.credits.enter')}</LinkButton>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

function Reverse({ found: r }: { found: SupplierReturn }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const reverse = useOrgMutation<SupplierReturn, Record<string, string>>(({ reason }) => ({ path: `purchasing/returns/${r.id}/reverse`, here: true, body: { version: r.version, reason } }))
  return (
    <section className="space-y-3">
      <CardTitle action={<Button aria-expanded={open} onClick={() => setOpen(!open)}>{t(open ? 'common.cancel' : 'purchasing.receipts.reverse')}</Button>}>{t('purchasing.returns.mistake')}</CardTitle>
      {open && (
        <>
          <p className="text-sm text-neutral-600">{t('purchasing.returns.reverseHelp')}</p>
          <Form pending={reverse.isPending} error={reverse.error} submit={t('purchasing.returns.reverseAction')} onSubmit={reverse.mutate}>
            <Field name="reason" label={t('purchasing.receipts.reverseReason')} maxLength={300} required autoFocus />
          </Form>
        </>
      )}
    </section>
  )
}

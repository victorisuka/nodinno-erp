import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/api/client'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { upload } from '@/features/socle/billing'
import { REFUSALS, optional, type Receipt, type ReceivableLine } from './model'

type Row = {
  key: string; line_key: string; delivered: string; refused: string; refusal_reason: string; warehouse_id: string
  by_stock_unit: boolean; lot: string; expires_on: string; temperature: string
}
let count = 0
const blank = (line: ReceivableLine, change: Partial<Row> = {}): Row => ({
  key: `n${count++}`, line_key: line.line_key, delivered: '', refused: '', refusal_reason: '', warehouse_id: line.warehouse_id ?? '',
  by_stock_unit: false, lot: '', expires_on: '', temperature: '', ...change,
})

/** Saisie d'une livraison, au quai, sur téléphone ou tablette. Rien n'entre en stock avant la validation. */
export function ReceiptEditor({ receipt: r }: { receipt: Receipt }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const path = `purchasing/receipts/${r.id}`
  const [rows, setRows] = useState<Row[]>(() => r.lines.map((l) => ({
    key: `n${count++}`, line_key: l.line_key, delivered: plain(l.delivered), refused: Number(l.refused) ? plain(l.refused) : '', refusal_reason: l.refusal_reason ?? '',
    warehouse_id: l.warehouse_id ?? '', by_stock_unit: l.by_stock_unit, lot: l.lot, expires_on: l.expires_on ?? '', temperature: plain(l.temperature),
  })))
  const [head, setHead] = useState({ received_on: r.received_on, delivery_note: r.delivery_note })
  // Version de ce qui est à l'écran : une saisie faite ailleurs entre-temps se verra à l'enregistrement.
  const [version, setVersion] = useState(r.version)
  const [reason, setReason] = useState('')
  const [saved, setSaved] = useState(false)
  const [photo, setPhoto] = useState<{ busy: boolean; error: unknown }>({ busy: false, error: null })
  const keep = (made: Receipt) => setVersion(made.version)
  const save = useOrgMutation<Receipt>(() => ({
    path, method: 'PATCH', here: true,
    body: {
      ...head, version,
      lines: rows.map((row) => ({
        line_key: row.line_key, by_stock_unit: row.by_stock_unit, warehouse_id: row.warehouse_id || null,
        delivered: optional(row.delivered), refused: optional(row.refused), refusal_reason: optional(row.refused) ? row.refusal_reason : '',
        lot: row.lot, expires_on: row.expires_on || null, temperature: optional(row.temperature),
      })),
    },
  }), keep)
  const validate = useOrgMutation<Receipt, { version: number; confirm_expiry: boolean }>((body) => ({
    path: `${path}/validate`, here: true, body: { ...body, ...(reason.trim() ? { excess_reason: reason } : {}) },
  }))
  const ask = useOrgMutation<Receipt>(() => ({ path: `${path}/ask`, here: true, body: { version } }), (made) => { keep(made); validate.reset() })
  const drop = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/receptions'))
  const code = validate.error instanceof ApiError ? validate.error.code : ''
  const near = code === 'PEREMPTION_PROCHE'
  const busy = save.isPending || validate.isPending || ask.isPending || drop.isPending || photo.busy
  /** Ce qui a été refusé n'est plus ce qui est à l'écran : l'accord et la confirmation se redemandent. */
  function touched() {
    setSaved(false)
    if (validate.error) { validate.reset(); setReason('') }
  }
  const change = (key: string, values: Partial<Row>) => { touched(); setRows(rows.map((row) => (row.key === key ? { ...row, ...values } : row))) }
  const fill = (values: Partial<typeof head>) => { touched(); setHead({ ...head, ...values }) }
  // Les erreurs restent dans chaque demande, qui les montre.
  const store = () => save.mutateAsync(undefined).then(() => setSaved(true), () => undefined)
  const finish = (confirm_expiry: boolean) => save.mutateAsync(undefined).then((made) => validate.mutateAsync({ version: made.version, confirm_expiry })).catch(() => undefined)
  function conform() {
    touched()
    const seen = new Set<string>()
    setRows(rows.map((row) => {
      const line = r.order_lines.find((l) => l.line_key === row.line_key)
      if (!line || seen.has(row.line_key)) return row
      seen.add(row.line_key)
      return { ...row, delivered: plain(line.remaining), refused: '', refusal_reason: '', by_stock_unit: false }
    }))
  }
  async function attach(file: File | undefined) {
    if (!file) return
    const data = new FormData()
    data.append('file', file)
    setPhoto({ busy: true, error: null })
    try {
      keep(await upload<Receipt>(`${path}/photo`, { organisationId, establishmentId }, data))
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      setPhoto({ busy: false, error: null })
    } catch (error) {
      setPhoto({ busy: false, error })
    }
  }
  const missing = r.order_lines.filter((l) => !rows.some((row) => row.line_key === l.line_key))
  const gone = rows.filter((row) => !r.order_lines.some((l) => l.line_key === row.line_key))
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); void finish(false) }}>
      <section className="space-y-4">
        <div className="form-grid">
          <Field type="date" label={t('purchasing.receipts.receivedOn')} value={head.received_on} onChange={(e) => fill({ received_on: e.target.value })} required />
          <Field label={t('purchasing.receipts.deliveryNote')} value={head.delivery_note} maxLength={60} onChange={(e) => fill({ delivery_note: e.target.value })} />
          <Field type="file" accept="image/jpeg,image/png,application/pdf" label={t(r.photo_type ? 'purchasing.receipts.photoReplace' : 'purchasing.receipts.photo')} disabled={busy} onChange={(e) => void attach(e.target.files?.[0])} />
        </div>
        <ErrorMessage error={photo.error} />
      </section>
      <section className="space-y-4">
        <CardTitle action={!r.blind && <Button disabled={busy} onClick={conform}>{t('purchasing.receipts.conform')}</Button>}>{t('purchasing.receipts.lines')}</CardTitle>
        <p className="text-sm text-neutral-600">{t(r.blind ? 'purchasing.receipts.blindHelp' : 'purchasing.receipts.linesHelp')}</p>
        <ul className="divide-y">
          {rows.map((row, index) => {
            const line = r.order_lines.find((l) => l.line_key === row.line_key)
            return line && (
              <Line key={row.key} line={line} row={row} places={r.warehouses} twin={rows.findIndex((other) => other.line_key === row.line_key) !== index}
                onChange={(values) => change(row.key, values)}
                onSplit={() => { touched(); setRows([...rows.slice(0, index + 1), blank(line, { warehouse_id: row.warehouse_id, by_stock_unit: row.by_stock_unit }), ...rows.slice(index + 1)]) }}
                onRemove={() => { touched(); setRows(rows.filter((other) => other.key !== row.key)) }} />
            )
          })}
        </ul>
        {gone.length > 0 && (
          <p role="status">{t('purchasing.receipts.gone')} <Button onClick={() => { touched(); setRows(rows.filter((row) => !gone.includes(row))) }}>{t('purchasing.remove')}</Button></p>
        )}
        {missing.length > 0 && (
          <Select label={t('purchasing.receipts.addLine')} value="" onChange={(e) => { const line = missing.find((l) => l.line_key === e.target.value); if (line) { touched(); setRows([...rows, blank(line)]) } }}>
            <option value="">{t('purchasing.choose')}</option>
            {missing.map((l) => <option key={l.line_key} value={l.line_key}>{l.label}</option>)}
          </Select>
        )}
      </section>
      <section className="space-y-3">
        <ErrorMessage error={save.error ?? validate.error ?? ask.error ?? drop.error} />
        {code === 'TOLERANCE_DEPASSEE' && (canHere('goods_receipt.exceed') ? (
          <div className="space-y-3">
            <Field label={t('purchasing.receipts.acceptExcess')} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
            <Button disabled={busy || !reason.trim()} onClick={() => void finish(false)}>{t('purchasing.receipts.acceptAction')}</Button>
          </div>
        ) : <Button disabled={busy} onClick={() => ask.mutate(undefined)}>{t('purchasing.receipts.ask')}</Button>)}
        {ask.isSuccess && r.excess_asked && <p role="status">{t('purchasing.receipts.asked')}</p>}
        {saved && <p role="status">{t('purchasing.receipts.saved')}</p>}
        <div className="flex flex-wrap gap-2">
          {near
            ? <Button variant="primary" disabled={busy} onClick={() => void finish(true)}>{t('purchasing.receipts.confirmNear')}</Button>
            : <Button type="submit" disabled={busy}>{t('purchasing.receipts.validate')}</Button>}
          <Button disabled={busy} onClick={() => void store()}>{t('purchasing.receipts.save')}</Button>
          <Button variant="danger" disabled={busy} onClick={() => window.confirm(t('purchasing.receipts.confirmDrop')) && drop.mutate(undefined)}>{t('purchasing.receipts.drop')}</Button>
        </div>
      </section>
    </form>
  )
}

function Line({ line, row, places, twin, onChange, onSplit, onRemove }: {
  line: ReceivableLine; row: Row; places: Receipt['warehouses']; twin: boolean
  onChange: (values: Partial<Row>) => void; onSplit: () => void; onRemove: () => void
}) {
  const { t } = useTranslation()
  const stockUnit = line.stock_unit ? t(`inventory.units.${line.stock_unit}`) : ''
  const packed = !!line.stock_unit && Number(line.factor) !== 1
  const unit = (row.by_stock_unit ? stockUnit : line.unit) || stockUnit
  const factor = row.by_stock_unit ? Number(line.factor) : 1
  const typed = (name: 'delivered' | 'refused' | 'temperature') => ({
    value: row[name], inputMode: 'decimal' as const, onChange: (e: { target: { value: string } }) => onChange({ [name]: e.target.value }),
  })
  return (
    <li className="space-y-3 py-4">
      <div>
        <p><strong>{line.label}</strong>{twin && ` · ${t('purchasing.receipts.otherLot')}`}</p>
        <p className="text-sm text-neutral-600">
          {[
            !twin && line.remaining !== null && t('purchasing.receipts.awaited', { quantity: quantity(Number(line.remaining) * factor, unit) }),
            packed && t('purchasing.pack', { unit: line.unit, factor: quantity(line.factor, stockUnit) }),
            line.is_weighed && t('purchasing.weighed'),
          ].filter(Boolean).join(' · ')}
        </p>
      </div>
      <div className="form-grid">
        <Field label={t('purchasing.receipts.delivered', { unit })} pattern={NUMBER} {...typed('delivered')} />
        <Field label={t('purchasing.receipts.refused', { unit })} pattern={NUMBER} {...typed('refused')} />
        {Number(optional(row.refused)) > 0 && (
          <Select label={t('purchasing.receipts.refusal')} value={row.refusal_reason} onChange={(e) => onChange({ refusal_reason: e.target.value })} required>
            <option value="">{t('purchasing.choose')}</option>
            {REFUSALS.map((value) => <option key={value} value={value}>{t(`purchasing.receipts.refusals.${value}`)}</option>)}
          </Select>
        )}
        {line.tracks_expiry && (
          <>
            <Field type="date" label={t('purchasing.receipts.expiresOn')} value={row.expires_on} onChange={(e) => onChange({ expires_on: e.target.value })} />
            <Field label={t('purchasing.receipts.lot')} value={row.lot} maxLength={40} onChange={(e) => onChange({ lot: e.target.value })} />
          </>
        )}
        {line.needs_temperature && <Field label={t('purchasing.receipts.temperature')} pattern={`-?${NUMBER}`} {...typed('temperature')} />}
        {line.stock_unit && places.length > 1 && (
          <Select label={t('purchasing.receipts.place')} value={row.warehouse_id} onChange={(e) => onChange({ warehouse_id: e.target.value })}>
            {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        {packed && <label className="flex gap-2 text-sm"><input type="checkbox" checked={row.by_stock_unit} onChange={(e) => onChange({ by_stock_unit: e.target.checked, delivered: '', refused: '' })} /> {t('purchasing.receipts.countIn', { unit: stockUnit })}</label>}
        {line.tracks_expiry && <Button aria-label={t('purchasing.receipts.splitNamed', { name: line.label })} onClick={onSplit}>{t('purchasing.receipts.split')}</Button>}
        {twin && <Button aria-label={t('purchasing.removeNamed', { name: line.label })} onClick={onRemove}>{t('purchasing.remove')}</Button>}
      </div>
    </li>
  )
}

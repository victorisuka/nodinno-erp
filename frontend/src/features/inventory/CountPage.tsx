import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { plain as fold } from '@/features/shell/nav'
import { amount } from '@/features/socle/billing'
import { COUNT_TONES, NUMBER, decimal, plain, quantity, useStock, type CountLine, type CountSheet } from './model'

/** Un inventaire : feuille de comptage à l'aveugle, puis écarts et décision (EF-INV-06). */
export function CountPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const query = useHereQuery<CountSheet>(`inventory/counts/${id}`)
  if (!establishmentId) return <AdminPage title={t('menu.inventory.counts')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const count = query.data
  if (!count) return <AdminPage title={t('menu.inventory.counts')} back="/inventaires" loading={query.isPending} error={query.error}>{null}</AdminPage>
  const counting = count.status === 'ouvert'
  return (
    <AdminPage title={t('inventory.counts.titleIn', { number: count.number, warehouse: count.warehouse_name })} back="/inventaires"
      subtitle={t('inventory.counts.opened', { date: new Date(count.opened_at).toLocaleString('fr-FR'), name: count.opened_by ?? '—' })}
      actions={<Button onClick={() => window.print()}>{t(counting ? 'inventory.counts.print' : 'stay.print')}</Button>}>
      <p><Badge tone={COUNT_TONES[count.status!]}>{t(`inventory.counts.statuses.${count.status}`)}</Badge></p>
      {count.reason && <p>{t('inventory.counts.cancelledFor', { reason: count.reason })}</p>}
      {count.waiting > 0 && <p className="print:hidden">{t('inventory.counts.waiting', { count: count.waiting })}</p>}
      {counting ? <Counting count={count} editable={canHere('stock_movement.create')} /> : <Gaps count={count} />}
      {counting && <PaperSheet lines={count.lines} />}
      {count.status === 'a_valider' && (canHere('stock_count.validate') ? <Decision count={count} /> : <p>{t('inventory.counts.waitingManager')}</p>)}
      {counting && canHere('stock_count.validate') && <Cancel id={count.id} />}
    </AdminPage>
  )
}

function Counting({ count, editable }: { count: CountSheet; editable: boolean }) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [left, setLeft] = useState(false)
  const [extra, setExtra] = useState<string[]>([])
  const stock = useStock(false, editable)
  const path = `inventory/counts/${count.id}`
  const submit = useOrgMutation(() => ({ path: `${path}/submit`, here: true }))
  const done = count.lines.filter((l) => l.counted !== null).length
  const missing = count.lines.length - done
  const listed = new Set([...count.lines.map((l) => l.item_id), ...extra])
  const added: CountLine[] = (stock.data?.items ?? []).filter((i) => extra.includes(i.id) && !count.lines.some((l) => l.item_id === i.id))
    .map((i) => ({ ...i, item_id: i.id, counted: null, note: '', counted_by: null, expected: null, gap: null, value: null }))
  const shown = [...added, ...count.lines].filter((l) => fold(`${l.name} ${l.code} ${l.family}`).includes(fold(search)) && (!left || l.counted === null))
  const others = stock.data?.items.filter((i) => !listed.has(i.id)) ?? []
  return (
    <div className="space-y-4 print:hidden">
      <p>{t('inventory.counts.progress', { done, total: count.lines.length })}</p>
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <Field type="search" label={t('inventory.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="flex gap-2 pb-2"><input type="checkbox" checked={left} onChange={(e) => setLeft(e.target.checked)} /> {t('inventory.counts.onlyLeft')}</label>
      </div>
      {shown.length === 0 && <p>{t(count.lines.length ? 'inventory.noMatch' : 'inventory.counts.empty')}</p>}
      <ul className="card divide-y">
        {shown.map((l) => <LineForm key={l.item_id} path={path} line={l} editable={editable} />)}
      </ul>
      {editable && others.length > 0 && (
        <Select label={t('inventory.counts.addItem')} value="" onChange={(e) => { if (e.target.value) setExtra([...extra, e.target.value]) }}>
          <option value="">{t('inventory.choose')}</option>
          {others.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </Select>
      )}
      {editable && (
        <div className="space-y-2">
          {missing > 0 && done > 0 && <p>{t('inventory.counts.left', { count: missing })}</p>}
          <ErrorMessage error={submit.error} />
          <Button variant="primary" className="min-h-11" disabled={!done || submit.isPending} onClick={() => submit.mutate(undefined)}>{t('inventory.counts.submit')}</Button>
        </div>
      )}
    </div>
  )
}

/** Chaque article s'enregistre seul : plusieurs personnes comptent ensemble sans s'effacer. */
function LineForm({ path, line, editable }: { path: string; line: CountLine; editable: boolean }) {
  const { t } = useTranslation()
  const [packs, setPacks] = useState('')
  const [units, setUnits] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const unit = t(`inventory.units.${line.unit}`)
  const typed = units ?? plain(line.counted)
  const save = useOrgMutation<CountSheet, string | null>((counted) => ({
    path: `${path}/lines`, method: 'PUT', here: true, body: { lines: [{ item_id: line.item_id, counted, note: note ?? line.note }] },
  }), () => { setPacks(''); setUnits(null); setNote(null) })
  const touched = packs !== '' || units !== null || note !== null
  const total = Number(decimal(packs) || 0) * Number(line.purchase_factor ?? 0) + Number(decimal(typed) || 0)
  return (
    <li>
      <form aria-label={line.name} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(total.toFixed(6)) }}>
        <div className="min-w-48 flex-1 self-center">
          <p className="font-semibold">{line.name}</p>
          <p className="text-sm text-neutral-600">
            {line.counted === null ? t('inventory.counts.notCounted')
              : t('inventory.counts.countedBy', { quantity: quantity(line.counted, unit), name: line.counted_by ?? '—' })}
          </p>
        </div>
        {editable && (
          <>
            {line.purchase_unit && <Field label={line.purchase_unit} className="w-24" inputMode="decimal" pattern={NUMBER} value={packs} onChange={(e) => { setPacks(e.target.value); if (units === null) setUnits('') }} />}
            <Field label={t('inventory.quantityIn', { unit })} className="w-28" inputMode="decimal" pattern={NUMBER} required={packs === ''} value={typed} onChange={(e) => setUnits(e.target.value)} />
            <Field label={t('inventory.counts.note')} maxLength={200} value={note ?? line.note} onChange={(e) => setNote(e.target.value)} />
            <Button type="submit" className="min-h-11" variant={touched ? 'primary' : 'secondary'} disabled={!touched || save.isPending} aria-label={t('inventory.counts.saveNamed', { name: line.name })}>
              {packs !== '' ? t('inventory.counts.saveTotal', { quantity: quantity(total, unit) }) : t('profile.save')}
            </Button>
            {line.counted !== null && !touched && <Button className="min-h-11" disabled={save.isPending} aria-label={t('inventory.counts.clearNamed', { name: line.name })} onClick={() => save.mutate(null)}>{t('inventory.counts.clear')}</Button>}
          </>
        )}
      </form>
      <ErrorMessage error={save.error} />
    </li>
  )
}

/** À imprimer pour compter au crayon : sans ce que le stock annonce. */
function PaperSheet({ lines }: { lines: CountLine[] }) {
  const { t } = useTranslation()
  return (
    <table className="hidden w-full text-left text-sm print:table">
      <thead><tr><th>{t('inventory.item')}</th><th>{t('inventory.unit')}</th><th>{t('inventory.counts.counted')}</th><th>{t('inventory.counts.note')}</th></tr></thead>
      <tbody>
        {lines.map((l) => (
          <tr key={l.item_id} className="border-b">
            <td className="py-3">{l.name} <span className="text-neutral-600">{l.code}</span></td>
            <td>{t(`inventory.units.${l.unit}`)}{l.purchase_unit && ` · ${t('inventory.packagingOf', { packaging: l.purchase_unit, quantity: quantity(l.purchase_factor!, t(`inventory.units.${l.unit}`)) })}`}</td>
            <td className="w-28" /><td className="w-40" />
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Gaps({ count }: { count: CountSheet }) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  const gaps = count.lines.filter((l) => l.gap !== null && Number(l.gap) !== 0)
  const uncounted = count.lines.filter((l) => l.counted === null)
  const sum = (sign: number) => gaps.reduce((n, l) => n + (Number(l.value) * sign > 0 ? Number(l.value) : 0), 0)
  const rows = all ? count.lines : gaps
  return (
    <div className="space-y-4">
      <p>
        {gaps.length === 0 ? t('inventory.counts.noGap')
          : t('inventory.counts.totals', { count: gaps.length, lost: amount(Math.abs(sum(-1)), count.currency), found: amount(sum(1), count.currency) })}
      </p>
      {gaps.some((l) => l.value === null) && <p className="text-sm text-neutral-600">{t('inventory.counts.noCost')}</p>}
      {uncounted.length > 0 && <p>{t('inventory.counts.unchanged', { count: uncounted.length, names: uncounted.map((l) => l.name).join(', ') })}</p>}
      <label className="flex gap-2 print:hidden"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> {t('inventory.counts.showAll')}</label>
      {rows.length > 0 && (
        <div className="card overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead>
              <tr>
                <th className="py-2 pr-4">{t('inventory.item')}</th>
                {(['expected', 'counted', 'gap', 'value'] as const).map((h) => <th key={h} className="px-3 py-2 text-right">{t(`inventory.counts.${h}`)}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.map((l) => (
                <tr key={l.item_id} className="border-t">
                  <td className="min-w-32 py-2 pr-4"><strong>{l.name}</strong> <span className="text-neutral-600">({t(`inventory.units.${l.unit}`)})</span>{l.note && <span className="block text-neutral-600">{l.note}</span>}</td>
                  <td className="px-3 text-right">{quantity(l.expected!)}</td>
                  <td className="px-3 text-right">{l.counted === null ? t('inventory.counts.notCounted') : quantity(l.counted)}</td>
                  <td className="px-3 text-right font-semibold">{l.gap === null ? '—' : `${Number(l.gap) > 0 ? '+' : ''}${quantity(l.gap)}`}</td>
                  <td className="px-3 text-right">{l.value === null ? '—' : amount(l.value, count.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {count.closed_at && <p className="text-sm text-neutral-600">{t('inventory.counts.closed', { date: new Date(count.closed_at).toLocaleString('fr-FR'), name: count.closed_by ?? '—' })}</p>}
    </div>
  )
}

function Decision({ count }: { count: CountSheet }) {
  const { t } = useTranslation()
  const body = { version: count.version }
  const validate = useOrgMutation(() => ({ path: `inventory/counts/${count.id}/validate`, here: true, body }))
  const reopen = useOrgMutation(() => ({ path: `inventory/counts/${count.id}/reopen`, here: true, body }))
  const busy = validate.isPending || reopen.isPending
  return (
    <div className="space-y-3 print:hidden">
      <p>{t('inventory.counts.decisionHelp')}</p>
      <ErrorMessage error={validate.error ?? reopen.error} />
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" className="min-h-11" disabled={busy} onClick={() => validate.mutate(undefined)}>{t('inventory.counts.validate')}</Button>
        <Button className="min-h-11" disabled={busy} onClick={() => reopen.mutate(undefined)}>{t('inventory.counts.reopen')}</Button>
      </div>
      <Cancel id={count.id} />
    </div>
  )
}

function Cancel({ id }: { id: string }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState<string | null>(null)
  const cancel = useOrgMutation(() => ({ path: `inventory/counts/${id}/cancel`, here: true, body: { reason } }))
  if (reason === null) return <Button className="print:hidden" onClick={() => setReason('')}>{t('inventory.counts.cancel')}</Button>
  return (
    <form className="space-y-3 print:hidden" onSubmit={(e) => { e.preventDefault(); cancel.mutate(undefined) }}>
      <Field label={t('inventory.reason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
      <p className="text-sm text-neutral-600">{t('inventory.counts.cancelHelp')}</p>
      <ErrorMessage error={cancel.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={cancel.isPending}>{t('inventory.counts.confirmCancel')}</Button>
        <Button onClick={() => setReason(null)}>{t('common.back')}</Button>
      </div>
    </form>
  )
}

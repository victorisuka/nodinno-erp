import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { read } from './draft'
import { FREQUENCIES, SCHEDULE_KINDS, type CashSchedule, type CashTable, type Forecast } from './model'
import { LedgerFrame } from './shared'

const SPANS = [4, 13, 26]

/** E169 : prévision de trésorerie par semaine et par devise (Comptabilité, 9.4). Rien n'est écrit. */
export function ForecastPage() {
  const { t } = useTranslation()
  const [weeks, setWeeks] = useState(13)
  const found = useHereQuery<Forecast | undefined>(`accounting/cash-forecast?weeks=${weeks}`)
  const data = found.data
  return (
    <LedgerFrame title={t('menu.accounting.forecast')} help={t('accounting.forecast.help')}>
      {(situation) => {
        if (situation.ledger!.status !== 'actif') return <p>{t('accounting.entry.inactive')}</p>
        return (
          <>
            <div className="max-w-xs">
              <Select label={t('accounting.forecast.span')} value={weeks} onChange={(e) => setWeeks(Number(e.target.value))}>
                {SPANS.map((n) => <option key={n} value={n}>{t('accounting.forecast.weeks', { count: n })}</option>)}
              </Select>
            </div>
            {found.isPending && <Loading />}
            <ErrorMessage error={found.error} />
            {data?.tables.length === 0 && <p>{t('accounting.forecast.none')}</p>}
            {data?.tables.map((table) => <Table key={table.currency} table={table} data={data} />)}
            {data && data.accounts.length > 0 && (
              <section>
                <CardTitle>{t('accounting.forecast.accounts')}</CardTitle>
                <ul className="divide-y text-sm">
                  {data.accounts.map((a) => (
                    <li key={`${a.account_id}-${a.currency}`} className="flex flex-wrap justify-between gap-3 py-2">
                      <span><span className="tabular-nums">{a.number}</span> {a.label} {a.moving && <Badge tone="info">{t('accounting.forecast.moving')}</Badge>}</span>
                      <span className="tabular-nums">{amount(a.amount, a.currency)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <Schedules today={situation.today} currency={situation.currency} />
          </>
        )
      }}
    </LedgerFrame>
  )
}

function Table({ table, data }: { table: CashTable; data: Forecast }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<string | null>(null)
  const decimals = (table.opening.split('.')[1] ?? '').length
  const show = (value: string) => (Number(value) === 0 ? '' : Number(value).toLocaleString('fr-FR', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }))
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  const details = data.details.filter((d) => d.currency === table.currency && d.source === open)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.forecast.title', { currency: table.currency })}</CardTitle>
      <p>{t('accounting.forecast.opening', { amount: amount(table.opening, table.currency) })}</p>
      {table.low.length > 0 && <p role="alert"><Badge tone="critical">{t('accounting.forecast.low')}</Badge> {showDates(t('accounting.forecast.lowFrom', { day: data.weeks[table.low[0]].start, floor: amount(table.floor, table.currency) }))}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr><th className="py-2 pr-3 text-left">{t('accounting.forecast.week')}</th>{data.weeks.map((w) => <th key={w.start} className="whitespace-nowrap px-2 py-2 text-right">{showDates(w.start)}</th>)}</tr></thead>
          <tbody>
            {table.rows.map((r) => (
              <tr key={r.source} className="border-t">
                <td className="min-w-40 py-2 pr-3"><button type="button" className="text-left underline decoration-dotted" aria-expanded={open === r.source} onClick={() => setOpen(open === r.source ? null : r.source)}>{t(`accounting.forecast.sources.${r.source}`)}</button></td>
                {r.amounts.map((a, i) => <td key={i} className={cell}>{show(a)}</td>)}
              </tr>
            ))}
            <tr className="border-t bg-neutral-50 font-semibold">
              <td className="py-2 pr-3">{t('accounting.forecast.closing')}</td>
              {table.closing.map((a, i) => <td key={i} className={`${cell} ${table.low.includes(i) ? 'text-red-800' : ''}`}>{show(a) || '0'}</td>)}
            </tr>
            {table.possible.some((a) => Number(a) !== 0) && (
              <tr className="border-t text-neutral-600">
                <td className="py-2 pr-3">{t('accounting.forecast.possible')}</td>
                {table.possible.map((a, i) => <td key={i} className={cell}>{show(a)}</td>)}
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {open && (
        <ul className="divide-y text-sm">
          {details.length === 0 && <li className="py-2">{t('accounting.forecast.noDetail')}</li>}
          {details.map((d, i) => <li key={i} className="flex flex-wrap justify-between gap-3 py-2"><span>{showDates(d.day)} · {d.label}</span><span className="tabular-nums">{amount(d.amount, d.currency)}</span></li>)}
        </ul>
      )}
      {Number(table.late) !== 0 && <p className="text-sm">{t('accounting.forecast.late', { amount: amount(table.late, table.currency) })}</p>}
      {data.delay > 0 && <p className="text-sm text-neutral-600">{t('accounting.forecast.delay', { count: data.delay })}</p>}
    </section>
  )
}

function Schedules({ today, currency }: { today: string; currency: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<CashSchedule[]>('accounting/cash-schedules')
  const [editing, setEditing] = useState<string | null>(null)
  const remove = useOrgMutation<void, string>((id) => ({ path: `accounting/cash-schedules/${id}`, method: 'DELETE', here: true }))
  const may = canHere('cash_forecast.edit')
  const done = () => setEditing(null)
  return (
    <section>
      <CardTitle action={may && editing !== 'new' && <Button onClick={() => setEditing('new')}>{t('accounting.forecast.addSchedule')}</Button>}>{t('accounting.forecast.schedules')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.forecast.schedulesHelp')}</p>
      <ErrorMessage error={found.error ?? remove.error} />
      {editing === 'new' && <ScheduleForm today={today} currency={currency} onDone={done} />}
      <ul className="divide-y">
        {found.data?.map((s) => (
          <li key={s.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p><strong>{s.label}</strong> <span className="tabular-nums">{amount(s.incoming ? s.amount : -Number(s.amount), s.currency)}</span></p>
                <p className="text-sm text-neutral-600">{showDates(t(s.last_on ? 'accounting.forecast.until' : 'accounting.forecast.since', { kind: t(`accounting.forecast.kinds.${s.kind}`), frequency: t(`accounting.forecast.frequencies.${s.frequency}`), first: s.first_on, last: s.last_on }))}</p>
              </div>
              {may && editing !== s.id && (
                <div className="flex gap-2">
                  <Button aria-label={t('accounting.forecast.editNamed', { name: s.label })} onClick={() => setEditing(s.id)}>{t('accounting.edit')}</Button>
                  <Button aria-label={t('accounting.forecast.removeNamed', { name: s.label })} disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.forecast.removeConfirm', { name: s.label }))) remove.mutate(s.id) }}>{t('accounting.entry.remove')}</Button>
                </div>
              )}
            </div>
            {editing === s.id && <ScheduleForm row={s} today={today} currency={currency} onDone={done} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function ScheduleForm({ row, today, currency, onDone }: { row?: CashSchedule; today: string; currency: string; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<CashSchedule, Record<string, string>>((v) => ({
    path: `accounting/cash-schedules${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { kind: v.kind, label: v.label, incoming: v.incoming === 'oui', amount: String(read(v.amount)), currency: v.currency.trim().toUpperCase(), frequency: v.frequency, first_on: v.first_on, last_on: v.last_on || null, ...(row ? { version: row.version } : {}) },
  }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field name="label" label={t('accounting.forecast.label')} defaultValue={row?.label} maxLength={200} required />
        <Select name="kind" label={t('accounting.forecast.kind')} defaultValue={row?.kind ?? 'loyer'}>{SCHEDULE_KINDS.map((k) => <option key={k} value={k}>{t(`accounting.forecast.kinds.${k}`)}</option>)}</Select>
        <Select name="incoming" label={t('accounting.forecast.direction')} defaultValue={row?.incoming ? 'oui' : 'non'}>
          <option value="non">{t('accounting.forecast.out')}</option>
          <option value="oui">{t('accounting.forecast.in')}</option>
        </Select>
        <Field name="amount" inputMode="decimal" label={t('accounting.forecast.amount')} defaultValue={row ? String(Number(row.amount)).replace('.', ',') : ''} required />
        <Field name="currency" label={t('accounting.forecast.currency')} defaultValue={row?.currency ?? currency} maxLength={3} required />
        <Select name="frequency" label={t('accounting.forecast.frequency')} defaultValue={row?.frequency ?? 'mois'}>{FREQUENCIES.map((f) => <option key={f} value={f}>{t(`accounting.forecast.frequencies.${f}`)}</option>)}</Select>
        <Field name="first_on" type="date" label={t('accounting.forecast.first')} defaultValue={row?.first_on ?? today} required />
        <Field name="last_on" type="date" label={t('accounting.forecast.last')} defaultValue={row?.last_on ?? ''} />
      </div>
      <Button onClick={onDone}>{t('common.cancel')}</Button>
    </Form>
  )
}

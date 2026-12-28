import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { days, type BalanceList, type BalanceRow, type Counter, type Movement } from './model'
import { Balances, HrPage } from './shared'

/** E227 : un solde ne se saisit jamais ; une reprise ou une correction s'ajoute, avec son motif. */
export function BalancesPage() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const [search, setSearch] = useState('')
  const found = useHereQuery<BalanceList>('hr/leave-balances')
  const rows = found.data?.rows.filter((r) => `${r.name} ${r.number}`.toLowerCase().includes(search.trim().toLowerCase()))
  return (
    <HrPage title={t('menu.hr.balances')} subtitle={t('hr.leave.balancesHelp')} loading={found.isPending} error={found.error}>
      {found.data && !found.data.ready && <section className="border-amber-400 bg-amber-50"><p>{t('hr.leave.notReady')}</p></section>}
      <section className="space-y-3">
        <Field type="search" label={t('hr.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
        {rows?.length === 0 && <p>{t('hr.noMatch')}</p>}
        <ul className="divide-y">
          {rows?.map((row) => (
            <li key={row.id} className="space-y-3 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p><strong>{row.name}</strong> <span className="text-sm text-neutral-600">{row.number}</span></p>
                <Button aria-expanded={open === row.id} aria-label={t('hr.leave.movementsNamed', { name: row.name })} onClick={() => setOpen(open === row.id ? '' : row.id)}>{t(open === row.id ? 'common.close' : 'hr.leave.movements')}</Button>
              </div>
              <Balances rows={row.balances} />
              {open === row.id && <Movements row={row} today={found.data!.today} />}
            </li>
          ))}
        </ul>
      </section>
    </HrPage>
  )
}

function Movements({ row, today }: { row: BalanceRow; today: string }) {
  const { t } = useTranslation()
  const [counter, setCounter] = useState<Counter>('conge_annuel')
  const [adding, setAdding] = useState(false)
  const found = useHereQuery<Movement[]>(`hr/leave-balances/${row.id}?counter=${counter}`)
  const add = useOrgMutation<unknown, Record<string, string>>((v) => ({ path: 'hr/leave-movements', here: true, body: { ...v, days: v.days.replace(',', '.'), employee_id: row.id, counter } }), () => setAdding(false))
  const empty = found.data?.length === 0
  return (
    <div className="card space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Select label={t('hr.leave.counter')} value={counter} onChange={(e) => { setCounter(e.target.value as Counter); setAdding(false) }}>
          {row.balances.map((b) => <option key={b.counter} value={b.counter}>{t(`hr.leave.counters.${b.counter}`)}</option>)}
        </Select>
        <Button onClick={() => { add.reset(); setAdding(!adding) }}>{t(adding ? 'common.cancel' : empty ? 'hr.leave.opening' : 'hr.leave.adjust')}</Button>
      </div>
      {adding && (
        <Form submit={t('hr.save')} pending={add.isPending} error={add.error} onSubmit={(v) => add.mutate({ ...v, kind: empty ? 'reprise' : 'ajustement' })}>
          <Field name="days" inputMode="decimal" pattern="-?[0-9]+([.,][0-9]{1,2})?" label={t(empty ? 'hr.leave.openingDays' : 'hr.leave.adjustDays')} required />
          <Field name="effective_on" type="date" max={today} defaultValue={today} label={t('hr.leave.on')} required />
          <Field name="reason" maxLength={300} label={t('hr.leave.origin')} required />
          {empty && <p className="text-sm text-neutral-600">{t('hr.leave.openingHelp')}</p>}
        </Form>
      )}
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {empty && !adding && <p>{t('hr.leave.noMovement')}</p>}
      {!!found.data?.length && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr>{['on', 'movement', 'daysColumn', 'balance'].map((k) => <th key={k} scope="col" className={k === 'on' || k === 'movement' ? 'text-left' : 'text-right'}>{t(`hr.leave.${k}`)}</th>)}</tr></thead>
            <tbody>
              {found.data.map((m) => (
                <tr key={m.id} className="border-t align-top">
                  <td className="py-2 pr-3">{showDates(m.effective_on)}</td>
                  <td className="py-2 pr-3">{t(`hr.leave.kinds.${m.kind}`)}{m.reason && <span className="block text-neutral-600">{m.reason}{m.by && ` (${m.by})`}</span>}</td>
                  <td className="py-2 text-right">{Number(m.days) > 0 && '+'}{days(m.days)}</td>
                  <td className="py-2 text-right">{days(m.balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { download } from '@/features/socle/billing'
import { decimalsOf, figure, type Aging, type Situation } from './model'
import { LedgerFrame } from './shared'

const COLUMNS = ['not_due', 'days_30', 'days_60', 'days_90', 'older', 'unallocated', 'total'] as const

/** E161 : ce que doivent les clients, ou ce qui est dû aux fournisseurs, par retard (8.5). */
export function AgingPage() {
  const { t } = useTranslation()
  return (
    <LedgerFrame title={t('menu.accounting.aging')} help={t('accounting.aging.help')}>
      {(situation) => (situation.ledger!.status === 'actif' ? <Table situation={situation} /> : <p>{t('accounting.entry.inactive')}</p>)}
    </LedgerFrame>
  )
}

function Table({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const side = params.get('side') || 'clients'
  const on = params.get('on') || situation.today
  const place = params.get('establishment') ?? ''
  const query = new URLSearchParams({ side, on })
  if (place) query.set('establishment', place)
  const found = useHereQuery<Aging>(`accounting/reports/aging?${query}`)
  const [failure, setFailure] = useState<unknown>(null)
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    setParams(next, { replace: true })
  }
  const data = found.data
  const decimals = data ? decimalsOf(data.totals.total) : 2
  const save = () => {
    const file = new URLSearchParams({ kind: `balance-agee-${side}`, start: `${on.slice(0, 4)}-01-01`, end: on })
    if (place) file.set('establishment', place)
    setFailure(null)
    download(`accounting/exports?${file}`, { organisationId, establishmentId }).catch(setFailure)
  }
  return (
    <>
      <section className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Select label={t('accounting.aging.side')} value={side} onChange={(e) => change('side', e.target.value)}>
          {(['clients', 'fournisseurs'] as const).map((s) => <option key={s} value={s}>{t(`accounting.aging.sides.${s}`)}</option>)}
        </Select>
        <Field type="date" label={t('accounting.aging.on')} value={on} onChange={(e) => e.target.value && change('on', e.target.value)} />
        {situation.places.length > 1 && (
          <Select label={t('accounting.entry.place')} value={place} onChange={(e) => change('establishment', e.target.value)}>
            <option value="">{t('accounting.balance.wholeCompany')}</option>
            {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        )}
        {canHere('accounting_report.export') && <Button onClick={save}>{t('accounting.aging.export')}</Button>}
      </section>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error ?? failure} />
      {data && (
        <section className="space-y-3">
          {data.drafts > 0 && <p className="text-sm">{t('accounting.aging.drafts', { count: data.drafts })}</p>}
          {data.rows.length === 0 ? <p>{t(`accounting.aging.empty.${side}`)}</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left">
                    <th className="py-2 pr-3">{t('accounting.aging.party')}</th>
                    {COLUMNS.map((c) => <th key={c} className="px-2 py-2 text-right">{t(`accounting.aging.columns.${c}`)}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => (
                    <tr key={`${row.account_id}-${row.third_party_id}`} className="border-t">
                      <td className="min-w-48 py-2 pr-3">
                        <Link className="font-semibold underline" to={`/lettrage?account=${row.account_id}&third_party=${row.third_party_id}`}>{row.name}</Link>
                        <span className="block text-neutral-600">{row.number} · {row.code}</span>
                      </td>
                      {COLUMNS.map((c) => <td key={c} className={`whitespace-nowrap px-2 py-2 text-right tabular-nums${c === 'total' ? ' font-semibold' : ''}`}>{figure(row[c], decimals)}</td>)}
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t font-semibold">
                    <td className="py-2">{t('accounting.total', { currency: data.currency })}</td>
                    {COLUMNS.map((c) => <td key={c} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(data.totals[c], decimals)}</td>)}
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  )
}

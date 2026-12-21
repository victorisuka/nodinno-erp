import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from './billing'

type Invoice = components['schemas']['Invoice']
type CustomerRow = components['schemas']['CustomerRow']
type Preview = components['schemas']['SplitPreviewPart']
type Group = components['schemas']['BillingGroup']
type Payer = { id: string; name: string; percent: string }

/** E47 Facture partagée : chaque payeur reçoit sa propre facture (section 5.5, RG-FAC-11). */
export function SplitSection({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'lignes' | 'pourcentage'>('lignes')
  const [payers, setPayers] = useState<Payer[]>([{ id: invoice.customer_id, name: invoice.customer_name, percent: '50' }])
  const [owners, setOwners] = useState<Record<string, number>>({})
  const [search, setSearch] = useState('')
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`, open && search.length > 1)
  const body = () => ({
    mode,
    parts: payers.map((p, index) =>
      mode === 'lignes'
        ? { customer_id: p.id, line_ids: invoice.lines.filter((l) => (owners[l.id] ?? 0) === index).map((l) => l.id) }
        : { customer_id: p.id, percent: p.percent },
    ),
  })
  const preview = useOrgMutation<Preview[], void>(() => ({ path: `socle/invoices/${invoice.id}/split-preview`, here: true, body: body() }))
  const issue = useOrgMutation<Group, void>(
    () => ({ path: `socle/invoices/${invoice.id}/split`, here: true, body: body() }),
    (group) => navigate(`/factures/${group.parts[0]?.id ?? ''}`),
  )
  const totalPercent = payers.reduce((sum, p) => sum + Number(p.percent || 0), 0)
  if (!open) return <Button onClick={() => setOpen(true)}>{t('split.open')}</Button>
  return (
    <section className="space-y-3 rounded border border-neutral-300 p-3">
      <h2 className="text-lg font-medium">{t('split.title')}</h2>
      <p className="text-sm text-neutral-600">{t('split.intro')}</p>
      <Select label={t('split.mode')} value={mode} onChange={(e) => { setMode(e.target.value as 'lignes' | 'pourcentage'); preview.reset() }}>
        <option value="lignes">{t('split.modes.lignes')}</option>
        <option value="pourcentage">{t('split.modes.pourcentage')}</option>
      </Select>
      <ul className="space-y-1">
        {payers.map((p, index) => (
          <li key={p.id} className="flex flex-wrap items-center gap-2">
            <strong>{index + 1}.</strong> {p.name}
            {mode === 'pourcentage' && (
              <input aria-label={t('split.percent')} type="number" min={0} max={100} step="0.01" value={p.percent}
                onChange={(e) => setPayers(payers.map((q, i) => (i === index ? { ...q, percent: e.target.value } : q)))}
                className="w-24 rounded border border-neutral-400 px-2 py-1" />
            )}
            {mode === 'pourcentage' && '%'}
            {index > 0 && (
              <button type="button" className="underline" onClick={() => { setPayers(payers.filter((_, i) => i !== index)); setOwners({}) }}>
                {t('split.remove')}
              </button>
            )}
          </li>
        ))}
      </ul>
      {mode === 'pourcentage' && totalPercent !== 100 && <p className="text-sm text-amber-700">{t('split.percentTotal', { total: totalPercent })}</p>}
      <Field label={t('split.addPayer')} value={search} onChange={(e) => setSearch(e.target.value)} />
      <ul className="text-sm">
        {found.data?.results.filter((c) => !payers.some((p) => p.id === c.id)).slice(0, 6).map((c) => (
          <li key={c.id}>
            <button type="button" className="underline" onClick={() => { setPayers([...payers, { id: c.id, name: c.name, percent: '0' }]); setSearch('') }}>
              {c.name} ({c.number})
            </button>
          </li>
        ))}
      </ul>
      {mode === 'lignes' && (
        <table className="w-full text-sm">
          <tbody>
            {invoice.lines.map((l) => (
              <tr key={l.id} className="border-t">
                <td>{l.label}</td>
                <td>{amount(l.total, invoice.currency)}</td>
                <td>
                  <select aria-label={t('split.payerOf', { label: l.label })} value={owners[l.id] ?? 0}
                    onChange={(e) => setOwners({ ...owners, [l.id]: Number(e.target.value) })}
                    className="rounded border border-neutral-400 px-2 py-1">
                    {payers.map((p, index) => <option key={p.id} value={index}>{p.name}</option>)}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="flex flex-wrap gap-2">
        <Button disabled={payers.length < 2 || preview.isPending} onClick={() => preview.mutate()}>{t('split.preview')}</Button>
        <Button className="bg-red-800" disabled={payers.length < 2 || issue.isPending}
          onClick={() => { if (window.confirm(t('split.confirm', { count: payers.length }))) issue.mutate() }}>
          {t('split.issue')}
        </Button>
        <Button onClick={() => setOpen(false)}>{t('common.cancel')}</Button>
      </div>
      <ErrorMessage error={preview.error ?? issue.error} />
      {preview.data && (
        <table className="text-sm">
          <tbody>
            {preview.data.map((part) => (
              <tr key={part.customer_id} className="border-t">
                <td className="pr-4">{part.customer_name}</td>
                <td className="pr-4">{t('split.ht', { value: amount(part.total_ht, invoice.currency) })}</td>
                <td className="font-medium">{amount(part.total, invoice.currency)}</td>
              </tr>
            ))}
            <tr className="border-t font-medium">
              <td className="pr-4">{t('split.sum')}</td><td />
              <td>{amount(preview.data.reduce((s, p) => s + Number(p.total), 0), invoice.currency)}</td>
            </tr>
          </tbody>
        </table>
      )}
    </section>
  )
}

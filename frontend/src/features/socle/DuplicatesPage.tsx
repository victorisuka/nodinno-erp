import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

type Pair = components['schemas']['DuplicatePair']
type Customer = components['schemas']['Customer']

// Champs repris de l'une ou l'autre fiche (services/customers.MERGE_FIELDS).
const FIELDS = [
  'first_name', 'last_name', 'company_name', 'category', 'language', 'currency',
  'credit_limit', 'payment_days', 'notes',
] as const

/** E42 Doublons et fusion : paires suggérées, choix champ par champ, effet annoncé (9.6). */
export function DuplicatesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const pairs = useHereQuery<Pair[]>('socle/customers/duplicate-pairs')
  const [chosen, setChosen] = useState<Pair | null>(null)
  if (!establishmentId) {
    return <AdminPage title={t('menu.socle.duplicates')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  return (
    <AdminPage title={t('menu.socle.duplicates')} loading={pairs.isPending} error={pairs.error}>
      <p className="text-sm text-neutral-600">{t('merge.intro')}</p>
      {pairs.data?.length === 0 && <p>{t('merge.none')}</p>}
      <ul className="divide-y">
        {pairs.data?.map((pair) => (
          <li key={`${pair.first.id}-${pair.second.id}`} className="py-2">
            <button type="button" className="underline" onClick={() => setChosen(pair)}>
              {pair.first.name} ({pair.first.number}) ↔ {pair.second.name} ({pair.second.number})
            </button>{' '}
            · {pair.reasons.map((r) => t(`merge.reasons.${r}`)).join(', ')}
          </li>
        ))}
      </ul>
      {chosen && <MergeForm key={`${chosen.first.id}-${chosen.second.id}`} pair={chosen} />}
    </AdminPage>
  )
}

function MergeForm({ pair }: { pair: Pair }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [keepFirst, setKeepFirst] = useState(true)
  const [choices, setChoices] = useState<Record<string, 'keep' | 'drop'>>({})
  const first = useHereQuery<Customer>(`socle/customers/${pair.first.id}`)
  const second = useHereQuery<Customer>(`socle/customers/${pair.second.id}`)
  const keep = keepFirst ? first.data : second.data
  const drop = keepFirst ? second.data : first.data
  const merge = useOrgMutation<Customer, void>(
    () => ({ path: 'socle/customers/merge', here: true, body: { keep_id: keep?.id, drop_id: drop?.id, choices } }),
    (kept) => navigate(`/clients/${kept.id}`),
  )
  if (!keep || !drop) return null
  const value = (c: Customer, f: (typeof FIELDS)[number]) => {
    const v = (c as unknown as Record<string, unknown>)[f]
    return v === null || v === undefined || v === '' ? '—' : String(v)
  }
  return (
    <section className="space-y-3 rounded border border-neutral-300 p-3">
      <h2 className="text-lg font-medium">{t('merge.title')}</h2>
      <p className="text-sm">
        {t('merge.keeping', { keep: `${keep.name} (${keep.number})`, drop: `${drop.name} (${drop.number})` })}{' '}
        <button type="button" className="underline" onClick={() => { setKeepFirst(!keepFirst); setChoices({}) }}>{t('merge.swap')}</button>
      </p>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left"><th>{t('merge.field')}</th><th>{keep.number}</th><th>{drop.number}</th></tr>
        </thead>
        <tbody>
          {FIELDS.map((f) => (
            <tr key={f} className="border-t">
              <td>{t(`merge.fields.${f}`)}</td>
              {(['keep', 'drop'] as const).map((side) => (
                <td key={side}>
                  <label className="flex gap-2">
                    <input type="radio" name={f} checked={(choices[f] ?? 'keep') === side}
                      onChange={() => setChoices({ ...choices, [f]: side })} />
                    {value(side === 'keep' ? keep : drop, f)}
                  </label>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-sm">{t('merge.effect', { drop: drop.number })}</p>
      <ErrorMessage error={merge.error} />
      <Button className="bg-red-800" disabled={merge.isPending}
        onClick={() => { if (window.confirm(t('merge.confirm', { drop: drop.number, keep: keep.number }))) merge.mutate() }}>
        {t('merge.do')}
      </Button>
    </section>
  )
}

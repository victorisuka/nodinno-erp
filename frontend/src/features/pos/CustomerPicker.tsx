import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Field } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import type { Customer } from './bills'
import { ErrorMessage } from './shared'

/** Client à facturer : le terminal ne montre que son nom et son numéro. */
export function CustomerPicker({ onPick }: { onPick: (customer: Customer) => void }) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const query = search.trim()
  const found = useHereQuery<Customer[]>(`pos/customers?q=${encodeURIComponent(query)}`, query.length >= 2)
  return (
    <div className="space-y-2">
      <Field label={t('pos.bills.findCustomer')} value={search} autoComplete="off" onChange={(e) => setSearch(e.target.value)} />
      <ErrorMessage error={found.error} />
      {query.length >= 2 && found.data?.length === 0 && <p>{t('pos.bills.noCustomer')}</p>}
      {query.length >= 2 && (
        <ul className="flex flex-wrap gap-2">
          {found.data?.map((c) => <li key={c.id}><Button className="min-h-11" onClick={() => onPick(c)}>{c.name} ({c.number})</Button></li>)}
        </ul>
      )}
    </div>
  )
}

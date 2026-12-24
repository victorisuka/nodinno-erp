import { useEffect, useEffectEvent, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Field } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import type { Creditor } from './model'

const named = (c: Creditor) => `${c.code} ${c.name}`

/** Fournisseur : un tiers de la comptabilité ou une fiche des Achats ; la liste suit ce qu'on tape. */
export function CreditorField({ initial = '', onChange }: { initial?: string; onChange: (creditor: Creditor | null) => void }) {
  const { t } = useTranslation()
  const listId = useId()
  const [text, setText] = useState(initial)
  // Fournisseur déjà enregistré : il reste choisi tant qu'on n'y touche pas.
  const [touched, setTouched] = useState(!initial)
  const search = touched ? text.trim() : ''
  const found = useHereQuery<Creditor[]>(`accounting/creditors?${new URLSearchParams({ search })}`)
  const rows = found.data ?? []
  const wanted = text.trim().toLowerCase()
  const same = rows.filter((c) => c.name.toLowerCase() === wanted)
  const match = !touched ? undefined : rows.find((c) => named(c).toLowerCase() === wanted || c.code.toLowerCase() === wanted) ?? (same.length === 1 ? same[0] : undefined)
  // La liste peut arriver après la frappe : le nom complet se reconnaît alors tout seul.
  const report = useEffectEvent((creditor: Creditor) => onChange(creditor))
  useEffect(() => { if (match) report(match) }, [match])
  function type(value: string) {
    setText(value)
    setTouched(true)
    onChange(null)
  }
  return (
    <div>
      <Field label={t('accounting.expense.supplier')} list={listId} autoComplete="off" value={text} onChange={(e) => type(e.target.value)} required />
      <datalist id={listId} className="hidden">{rows.map((c) => <option key={c.third_party_id ?? c.supplier_id} value={named(c)} />)}</datalist>
      {touched && text.trim() && found.isSuccess && rows.length === 0 && <p className="mt-1 text-xs text-red-700">{t('accounting.expense.noSupplier')}</p>}
    </div>
  )
}

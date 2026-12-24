import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { STOCK_NATURES, type FamilyNature } from './model'

/** Nature de chaque famille d'articles : elle choisit les comptes des achats et du stock (7.4). */
export function NaturesSection() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const families = useHereQuery<FamilyNature[]>('accounting/stock-families')
  const [changed, setChanged] = useState<Record<string, string>>({})
  const save = useOrgMutation<FamilyNature[]>(() => ({
    path: 'accounting/stock-families', method: 'PUT', here: true, body: { families: Object.entries(changed).map(([name, nature]) => ({ name, nature })) },
  }), () => setChanged({}))
  const rows = families.data ?? []
  if (families.error) return <ErrorMessage error={families.error} />
  if (rows.length === 0) return null
  const missing = rows.filter((r) => !r.nature).length
  const may = canHere('posting_rule.publish')
  const count = Object.keys(changed).length
  return (
    <section className="space-y-3">
      <CardTitle action={count > 0 && <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate(undefined)}>{t('accounting.nature.save', { count })}</Button>}>
        {t('accounting.nature.title')}
      </CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.nature.help')}</p>
      {missing > 0 && <p role="status"><Badge tone="warning">{t('accounting.nature.missing', { count: missing })}</Badge></p>}
      <ErrorMessage error={save.error} />
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map((r) => (
          <li key={r.name}>
            <Select label={t('accounting.nature.family', { name: r.name || t('accounting.nature.noFamily'), count: r.items })} disabled={!may} value={changed[r.name] ?? r.nature} onChange={(e) => setChanged({ ...changed, [r.name]: e.target.value })}>
              <option value="" disabled>{t('accounting.choose')}</option>
              {STOCK_NATURES.map((n) => <option key={n} value={n}>{t(`accounting.nature.names.${n}`)}</option>)}
            </Select>
          </li>
        ))}
      </ul>
    </section>
  )
}

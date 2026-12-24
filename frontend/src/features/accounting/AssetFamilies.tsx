import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { AccountField } from './AccountField'
import { accountText, CHARGES, DEPRECIATED, findAccount, TANGIBLE, usable } from './draft'
import { useAccounts, type Account, type AssetFamily } from './model'


/** Familles : comptes et durée proposés à chaque nouvelle fiche. La durée se choisit, elle n'est jamais devinée. */
export function AssetFamilies() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const families = useHereQuery<AssetFamily[]>('accounting/fixed-asset-families')
  const may = canHere('fixed_asset.edit')
  const accounts = useAccounts(may)
  const [editing, setEditing] = useState<string | null>(null)
  if (families.isPending) return <Loading />
  if (families.error) return <ErrorMessage error={families.error} />
  return (
    <section>
      <CardTitle action={may && editing !== 'new' && <Button onClick={() => setEditing('new')}>{t('accounting.asset.newFamily')}</Button>}>{t('accounting.asset.views.familles')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.asset.familiesHelp')}</p>
      <ErrorMessage error={accounts.error} />
      {editing === 'new' && accounts.data && <FamilyForm accounts={accounts.data} onDone={() => setEditing(null)} />}
      {families.data.length === 0 && <p>{t('accounting.asset.noFamily')}</p>}
      <ul className="divide-y">
        {families.data.map((f) => (
          <li key={f.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="flex flex-wrap items-center gap-2"><strong>{f.label}</strong>{f.status === 'archive' && <Badge>{t('accounting.asset.archived')}</Badge>}</p>
                <p className="text-sm text-neutral-600">
                  {f.method === 'lineaire' ? t('accounting.asset.familyPlan', { months: f.months, asset: f.asset_account, depreciation: f.depreciation_account, charge: f.charge_account }) : t('accounting.asset.familyFixed', { asset: f.asset_account })}
                </p>
              </div>
              {may && editing !== f.id && <Button aria-label={t('accounting.asset.editNamed', { name: f.label })} onClick={() => setEditing(f.id)}>{t('accounting.edit')}</Button>}
            </div>
            {editing === f.id && accounts.data && <FamilyForm row={f} accounts={accounts.data} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function FamilyForm({ row, accounts, onDone }: { row?: AssetFamily; accounts: Account[]; onDone: () => void }) {
  const { t } = useTranslation()
  const named = (id: string | null | undefined) => accountText(accounts.find((a) => a.id === id))
  const [form, setForm] = useState({
    label: row?.label ?? '', method: row?.method ?? 'lineaire', months: row?.months ? String(row.months) : '', status: row?.status ?? 'actif',
    asset: named(row?.asset_account_id), depreciation: named(row?.depreciation_account_id), charge: named(row?.charge_account_id),
  })
  const set = (part: Partial<typeof form>) => setForm({ ...form, ...part })
  const save = useOrgMutation<AssetFamily>((body) => ({ path: `accounting/fixed-asset-families${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true, body }), onDone)
  const lists = { asset: usable(accounts, TANGIBLE), depreciation: usable(accounts, DEPRECIATED), charge: usable(accounts, CHARGES) }
  const linear = form.method === 'lineaire'
  const id = (name: keyof typeof lists) => findAccount(form[name], lists[name])?.id ?? null
  const ready = id('asset') && (!linear || (id('depreciation') && id('charge')))
  return (
    <form className="my-4 space-y-4 rounded border border-neutral-200 p-3" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({
        label: form.label, method: form.method, status: form.status, months: linear ? Number(form.months) : null, asset_account_id: id('asset'),
        depreciation_account_id: linear ? id('depreciation') : null, charge_account_id: linear ? id('charge') : null, ...(row ? { version: row.version } : {}),
      })
    }}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label={t('accounting.asset.familyName')} maxLength={100} value={form.label} onChange={(e) => set({ label: e.target.value })} required />
        <Select label={t('accounting.asset.method')} value={form.method} onChange={(e) => set({ method: e.target.value as typeof form.method })}>
          {(['lineaire', 'non_amortissable'] as const).map((m) => <option key={m} value={m}>{t(`accounting.asset.methods.${m}`)}</option>)}
        </Select>
        {linear && <Field label={t('accounting.asset.months')} type="number" min={1} max={1200} value={form.months} onChange={(e) => set({ months: e.target.value })} required />}
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <AccountField label={t('accounting.asset.assetAccount')} value={form.asset} onChange={(asset) => set({ asset })} accounts={lists.asset} />
        {linear && <AccountField label={t('accounting.asset.depreciationAccount')} value={form.depreciation} onChange={(depreciation) => set({ depreciation })} accounts={lists.depreciation} />}
        {linear && <AccountField label={t('accounting.asset.chargeAccount')} value={form.charge} onChange={(charge) => set({ charge })} accounts={lists.charge} />}
      </div>
      {row && <label className="flex gap-2 text-sm"><input type="checkbox" checked={form.status === 'archive'} onChange={(e) => set({ status: e.target.checked ? 'archive' : 'actif' })} /> {t('accounting.asset.archiveFamily')}</label>}
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={save.isPending || !ready}>{t('accounting.save')}</Button>
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

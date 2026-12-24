import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, imageUrl, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { AccountField } from './AccountField'
import { AssetEditor } from './AssetEditor'
import { accountText, findAccount, read, TANGIBLE, usable } from './draft'
import { PartyField } from './EntryEditor'
import { Fact } from './ExpensePage'
import { ASSET_TONES, figure, useAccounts, type Asset, type AssetComponent, type AssetControl, type AssetFamily, type AssetSetup, type ExitPreview } from './model'
import { LedgerFrame } from './shared'

/** Ce qu'il faut avant de remplir une fiche. */
function useEditorData() {
  const setup = useHereQuery<AssetSetup | undefined>('accounting/fixed-assets/setup')
  const families = useHereQuery<AssetFamily[]>('accounting/fixed-asset-families')
  const control = useHereQuery<AssetControl | undefined>('accounting/fixed-assets/control')
  const error = setup.error ?? families.error ?? control.error
  return { error, pending: setup.isPending || families.isPending || control.isPending, setup: setup.data, families: families.data, control: control.data }
}

export function NewAssetPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { setup, families, control, pending, error } = useEditorData()
  const from = control?.candidates.find((c) => c.line_id === params.get('line'))
  return (
    <LedgerFrame title={t('accounting.asset.new')} loading={pending} error={error}>
      {() => {
        if (!setup || !families) return <p>{t('accounting.entry.inactive')}</p>
        if (!families.some((f) => f.status === 'actif')) return <p>{t('accounting.asset.familyFirst')} <Link className="underline" to="/immobilisations?view=familles">{t('accounting.asset.views.familles')}</Link></p>
        return <AssetEditor setup={setup} families={families} candidates={control?.candidates ?? []} from={from} onDone={(a) => navigate(`/immobilisations/${a.id}`)} />
      }}
    </LedgerFrame>
  )
}

export function AssetDetailPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Asset>(`accounting/fixed-assets/${id}`)
  const row = found.data
  return (
    <LedgerFrame title={row ? row.label : t('menu.accounting.assets')} loading={found.isPending} error={found.error}>
      {(situation) => row && <Detail key={row.version} row={row} currency={situation.currency} today={situation.today} />}
    </LedgerFrame>
  )
}

type Panel = 'edit' | 'place' | 'service' | 'exit' | null

function Detail({ row, currency, today }: { row: Asset; currency: string; today: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [panel, setPanel] = useState<Panel>(null)
  const path = `accounting/fixed-assets/${row.id}`
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/immobilisations'))
  const back = useOrgMutation<Asset>(() => ({ path: `${path}/dispose/cancel`, here: true, body: { version: row.version } }))
  const gone = row.status === 'sortie'
  const may = canHere('fixed_asset.edit') && !gone
  const depreciated = Number(row.cost) - Number(row.net)
  if (panel === 'edit') return <div className="space-y-4"><Button onClick={() => setPanel(null)}>{t('accounting.entry.leave')}</Button><Correct row={row} onDone={() => setPanel(null)} /></div>
  return (
    <>
      <section className="space-y-4">
        <p className="flex flex-wrap items-center gap-2">
          <strong className="text-lg tabular-nums">{amount(row.net, currency)}</strong>
          <span className="text-sm text-neutral-600">{t('accounting.asset.net')}</span>
          <Badge tone={ASSET_TONES[row.status]}>{t(`accounting.asset.statuses.${row.status}`)}</Badge>
        </p>
        <div className="flex flex-wrap gap-6">
          <Photo row={row} editable={may} />
          <dl className="grid flex-1 gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <Fact name={t('accounting.asset.codeShort')}>{row.code}</Fact>
            <Fact name={t('accounting.asset.family')}>{row.family}</Fact>
            <Fact name={t('accounting.asset.account')}>{row.account}</Fact>
            <Fact name={t('accounting.asset.cost')}>{amount(row.cost, currency)}</Fact>
            {!gone && <Fact name={t('accounting.asset.depreciated')}>{amount(depreciated, currency)}</Fact>}
            <Fact name={t('accounting.asset.acquiredOn')}>{showDates(row.acquired_on)}</Fact>
            <Fact name={t('accounting.asset.serviceOn')}>{row.in_service_on ? showDates(row.in_service_on) : t('accounting.asset.notYet')}</Fact>
            <Fact name={t('accounting.asset.where')}>{[row.establishment, row.department, row.location].filter(Boolean).join(' · ')}</Fact>
            {row.serial_number && <Fact name={t('accounting.asset.serial')}>{row.serial_number}</Fact>}
            {row.note && <Fact name={t('accounting.asset.note')}>{row.note}</Fact>}
          </dl>
        </div>
        {gone && (
          <p>
            {showDates(t(`accounting.asset.gone.${row.exit_kind as 'cession' | 'rebut'}`, { day: row.exit_on, price: row.exit_price === null ? '' : amount(row.exit_price, currency), reason: row.exit_reason }))}{' '}
            {row.exit_entry_id && <Link className="underline" to={`/ecritures/${row.exit_entry_id}`}>{t('accounting.asset.entry')}</Link>}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {may && row.status === 'en_cours' && <Button variant="primary" onClick={() => setPanel('service')}>{t('accounting.asset.putInService')}</Button>}
          {may && !row.started && <Button onClick={() => setPanel('edit')}>{t('accounting.edit')}</Button>}
          {may && row.started && <Button onClick={() => setPanel('place')}>{t('accounting.asset.move')}</Button>}
          {!gone && canHere('fixed_asset.dispose') && <Button onClick={() => setPanel('exit')}>{t('accounting.asset.dispose')}</Button>}
          {may && !row.started && <Button disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.asset.removeConfirm'))) remove.mutate(undefined) }}>{t('accounting.asset.remove')}</Button>}
          {gone && row.exit_draft && canHere('fixed_asset.dispose') && <Button disabled={back.isPending} onClick={() => { if (window.confirm(t('accounting.asset.exitCancelConfirm'))) back.mutate(undefined) }}>{t('accounting.asset.exitCancel')}</Button>}
          <Link className="self-center text-sm underline" to={`/immobilisations/etiquettes?search=${encodeURIComponent(row.code)}`}>{t('accounting.asset.label1')}</Link>
        </div>
        <ErrorMessage error={remove.error ?? back.error} />
        {panel === 'service' && <Service row={row} today={today} onCancel={() => setPanel(null)} />}
        {panel === 'place' && <Move row={row} onCancel={() => setPanel(null)} />}
        {panel === 'exit' && <Exit row={row} today={today} currency={currency} onCancel={() => setPanel(null)} />}
      </section>
      <section>
        <CardTitle>{t('accounting.asset.costs')}</CardTitle>
        <ul className="divide-y text-sm">
          {row.costs.map((c) => (
            <li key={c.id} className="flex flex-wrap justify-between gap-3 py-2">
              <span>{t(`accounting.asset.costKinds.${c.kind}`)}{c.label && ` · ${c.label}`} {c.entry_id && <Link className="underline" to={`/ecritures/${c.entry_id}`}>{c.entry}</Link>}</span>
              <span className="tabular-nums">{amount(c.amount, currency)}</span>
            </li>
          ))}
        </ul>
      </section>
      {row.components.map((c) => <Component key={c.id} asset={row} row={c} currency={currency} editable={may} single={row.components.length === 1} />)}
    </>
  )
}

function Correct({ row, onDone }: { row: Asset; onDone: () => void }) {
  const { setup, families, control, pending, error } = useEditorData()
  if (pending) return <Loading />
  if (error || !setup || !families) return <ErrorMessage error={error} />
  return <AssetEditor row={row} setup={setup} families={families} candidates={control?.candidates ?? []} onDone={onDone} />
}

function Photo({ row, editable }: { row: Asset; editable: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [url, setUrl] = useState('')
  const [error, setError] = useState<unknown>(null)
  const path = `accounting/fixed-assets/${row.id}/photo`
  useEffect(() => {
    if (!row.has_photo) return
    let made = ''
    let alive = true
    imageUrl(path, { organisationId, establishmentId }).then((found) => {
      made = found
      if (alive) setUrl(found)
      else URL.revokeObjectURL(found)
    }, (failure) => alive && setError(failure))
    return () => {
      alive = false
      if (made) URL.revokeObjectURL(made)
    }
  }, [path, row.has_photo, organisationId, establishmentId])
  const add = useMutation({
    mutationFn: (form: FormData) => upload<Asset>(path, { organisationId, establishmentId }, form),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  if (!row.has_photo && !editable) return null
  return (
    <div className="w-48 space-y-2">
      {url && <img src={url} alt={t('accounting.asset.photoOf', { name: row.label })} className="w-48 rounded border border-neutral-200 object-cover" />}
      {editable && <Field type="file" accept="image/jpeg,image/png" label={t(row.has_photo ? 'accounting.asset.changePhoto' : 'accounting.asset.addPhoto')} disabled={add.isPending} onChange={(e) => {
        const file = e.target.files?.[0]
        if (!file) return
        const form = new FormData()
        form.append('file', file)
        add.mutate(form)
      }} />}
      <ErrorMessage error={error ?? add.error} />
    </div>
  )
}

function Service({ row, today, onCancel }: { row: Asset; today: string; onCancel: () => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts()
  const families = useHereQuery<AssetFamily[]>('accounting/fixed-asset-families')
  const save = useOrgMutation<Asset, Record<string, unknown>>((body) => ({ path: `accounting/fixed-assets/${row.id}/service`, here: true, body: { version: row.version, ...body } }))
  const choices = usable(accounts.data ?? [], TANGIBLE)
  const proposed = accountText(choices.find((a) => a.id === families.data?.find((f) => f.id === row.family_id)?.asset_account_id))
  const [text, setText] = useState<string | null>(null)
  const account = findAccount(text ?? proposed, choices)
  if (accounts.isPending || families.isPending) return <Loading />
  return (
    <Form pending={save.isPending || !account} error={save.error ?? accounts.error ?? families.error} submit={t('accounting.asset.putInService')} onSubmit={(v) => save.mutate({ day: v.day, account_id: account!.id })}>
      <p className="text-sm text-neutral-600">{t('accounting.asset.serviceHelp', { account: row.account })}</p>
      <Field name="day" type="date" label={t('accounting.asset.serviceOn')} min={row.acquired_on} max={today} defaultValue={today} required />
      <AccountField label={t('accounting.asset.assetAccount')} value={text ?? proposed} onChange={setText} accounts={choices} />
      <Button onClick={onCancel}>{t('common.cancel')}</Button>
    </Form>
  )
}

function Move({ row, onCancel }: { row: Asset; onCancel: () => void }) {
  const { t } = useTranslation()
  const setup = useHereQuery<AssetSetup>('accounting/fixed-assets/setup')
  const save = useOrgMutation<Asset, Record<string, string>>((v) => ({ path: `accounting/fixed-assets/${row.id}`, method: 'PATCH', here: true, body: { ...v, establishment_id: row.establishment_id, version: row.version } }))
  if (!setup.data) return setup.error ? <ErrorMessage error={setup.error} /> : <Loading />
  const known = setup.data.departments.some((d) => d.id === row.department_id)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate}>
      <p className="text-sm text-neutral-600">{t('accounting.asset.moveHelp')}</p>
      <Field name="label" label={t('accounting.asset.label')} defaultValue={row.label} maxLength={200} required />
      <Select name="department_id" label={t('accounting.asset.department')} defaultValue={known ? row.department_id : ''} required>
        {!known && <option value="">{t('accounting.choose')}</option>}
        {setup.data.departments.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
      </Select>
      <Field name="location" label={t('accounting.asset.location')} defaultValue={row.location} maxLength={100} />
      <Field name="serial_number" label={t('accounting.asset.serial')} defaultValue={row.serial_number} maxLength={100} />
      <Field name="note" label={t('accounting.asset.note')} defaultValue={row.note} maxLength={500} />
      <Button onClick={onCancel}>{t('common.cancel')}</Button>
    </Form>
  )
}

/** Cession ou mise au rebut : les montants sont calculés, les comptes proposés puis confirmés. */
function Exit({ row, today, currency, onCancel }: { row: Asset; today: string; currency: string; onCancel: () => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts()
  const [form, setForm] = useState({ kind: 'cession' as 'cession' | 'rebut', day: today, price: '', reason: '', current: false })
  const [typed, setTyped] = useState<{ value?: string; income?: string; receivable?: string }>({})
  const [party, setParty] = useState({ party: '', partyId: '' })
  const set = (part: Partial<typeof form>) => setForm({ ...form, ...part })
  const preview = useHereQuery<ExitPreview>(`accounting/fixed-assets/${row.id}/dispose?day=${form.day}`, !!form.day)
  const save = useOrgMutation<Asset>((body) => ({ path: `accounting/fixed-assets/${row.id}/dispose`, here: true, body }))
  if (accounts.isPending) return <Loading />
  if (accounts.error) return <ErrorMessage error={accounts.error} />
  const seen = preview.data
  const proposed = seen && (form.current ? { value: seen.current_value, income: seen.current_income, receivable: seen.current_receivable } : { value: seen.value, income: seen.income, receivable: seen.receivable })
  const text = (name: keyof typeof typed) => typed[name] ?? accountText(proposed?.[name])
  const lists = { value: usable(accounts.data, ['65', '81']), income: usable(accounts.data, ['75', '82']), receivable: usable(accounts.data, ['41', '46', '48', '5']) }
  const found = { value: findAccount(text('value'), lists.value), income: findAccount(text('income'), lists.income), receivable: findAccount(text('receivable'), lists.receivable) }
  const sold = form.kind === 'cession'
  const ready = found.value && (!sold || (found.income && found.receivable && (!found.receivable.is_control || party.partyId)))
  const gain = seen && sold ? (read(form.price) || 0) - Number(seen.net) : null
  return (
    <form className="space-y-4 rounded border border-neutral-200 p-3" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({
        kind: form.kind, day: form.day, reason: form.reason, version: row.version, value_account_id: found.value!.id,
        ...(sold ? { price: String(read(form.price)), income_account_id: found.income!.id, receivable_account_id: found.receivable!.id, third_party_id: found.receivable!.is_control ? party.partyId : null } : {}),
      })
    }}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Select label={t('accounting.asset.exitKind')} value={form.kind} onChange={(e) => set({ kind: e.target.value as typeof form.kind })}>
          {(['cession', 'rebut'] as const).map((k) => <option key={k} value={k}>{t(`accounting.asset.exits.${k}`)}</option>)}
        </Select>
        <Field type="date" label={t('accounting.asset.exitOn')} value={form.day} max={today} onChange={(e) => set({ day: e.target.value })} required />
        {sold && <Field label={t('accounting.asset.price', { currency })} inputMode="decimal" value={form.price} onChange={(e) => set({ price: e.target.value })} required />}
        <Field label={t('accounting.asset.exitReason')} value={form.reason} maxLength={300} onChange={(e) => set({ reason: e.target.value })} required />
      </div>
      <ErrorMessage error={preview.error} />
      {seen && (
        <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <Fact name={t('accounting.asset.complement')}>{amount(seen.complement, currency)}</Fact>
          <Fact name={t('accounting.asset.depreciated')}>{amount(seen.depreciated, currency)}</Fact>
          <Fact name={t('accounting.asset.net')}>{amount(seen.net, currency)}</Fact>
          {gain !== null && <Fact name={t(gain < 0 ? 'accounting.asset.loss' : 'accounting.asset.gain')}>{amount(Math.abs(gain), currency)}</Fact>}
        </dl>
      )}
      {sold && <p className="text-sm text-neutral-600">{t('accounting.asset.taxHelp')}</p>}
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={form.current} onChange={(e) => { set({ current: e.target.checked }); setTyped({}) }} /> {t('accounting.asset.currentExit')}</label>
      <div className="grid gap-3 sm:grid-cols-3">
        <AccountField label={t('accounting.asset.valueAccount')} value={text('value')} onChange={(value) => setTyped({ ...typed, value })} accounts={lists.value} />
        {sold && <AccountField label={t('accounting.asset.incomeAccount')} value={text('income')} onChange={(income) => setTyped({ ...typed, income })} accounts={lists.income} />}
        {sold && <AccountField label={t('accounting.asset.receivableAccount')} value={text('receivable')} onChange={(receivable) => { setTyped({ ...typed, receivable }); setParty({ party: '', partyId: '' }) }} accounts={lists.receivable} />}
        {sold && found.receivable?.is_control && <PartyField line={party} account={found.receivable} onChange={setParty} />}
      </div>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="danger" disabled={save.isPending || !ready || !seen}>{t(`accounting.asset.exitSubmit.${form.kind}`)}</Button>
        <Button onClick={onCancel}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

function Component({ asset, row, currency, editable, single }: { asset: Asset; row: AssetComponent; currency: string; editable: boolean; single: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const save = useOrgMutation<Asset, Record<string, string>>((v) => ({
    path: `accounting/fixed-assets/${asset.id}/plan`, here: true, body: { component_id: row.id, months: Number(v.months), residual: String(read(v.residual)), reason: v.reason, version: asset.version },
  }))
  const decimals = (row.cost.split('.')[1] ?? '').length
  const linear = row.method === 'lineaire'
  return (
    <section>
      <CardTitle action={editable && linear && asset.started && !open && <Button aria-label={t('accounting.asset.replanNamed', { name: row.label })} onClick={() => setOpen(true)}>{t('accounting.asset.replan')}</Button>}>
        {single ? t('accounting.asset.schedule') : row.label}
      </CardTitle>
      <p className="text-sm text-neutral-600">
        {linear
          ? t('accounting.asset.planFacts', { cost: amount(row.cost, currency), residual: amount(row.residual, currency), months: row.months, depreciation: row.depreciation_account, charge: row.charge_account })
          : t('accounting.asset.methods.non_amortissable')}
        {Number(row.opening) > 0 && ` ${t('accounting.asset.openingFact', { amount: amount(row.opening, currency) })}`}
      </p>
      {open && (
        <Form pending={save.isPending} error={save.error} submit={t('accounting.asset.replanSubmit')} onSubmit={save.mutate}>
          <p className="text-sm text-neutral-600">{t('accounting.asset.replanHelp')}</p>
          <Field name="months" type="number" min={1} max={1200} label={t('accounting.asset.totalMonths')} defaultValue={row.months ?? ''} required />
          <Field name="residual" inputMode="decimal" label={t('accounting.asset.residual')} defaultValue={String(Number(row.residual)).replace('.', ',')} required />
          <Field name="reason" label={t('accounting.asset.replanReason')} maxLength={300} required />
          <Button onClick={() => setOpen(false)}>{t('common.cancel')}</Button>
        </Form>
      )}
      {row.schedule.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr>{(['year', 'amount', 'booked', 'total', 'net'] as const).map((c, i) => <th key={c} className={`px-2 py-2 ${i ? 'text-right' : 'text-left'}`}>{t(`accounting.asset.scheduleColumns.${c}`)}</th>)}</tr></thead>
            <tbody>
              {row.schedule.map((s) => (
                <tr key={s.year} className="border-t">
                  <td className="px-2 py-2 tabular-nums">{s.year}</td>
                  {[s.amount, s.booked, s.total, s.net].map((v, i) => <td key={i} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(v, decimals) || '0'}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

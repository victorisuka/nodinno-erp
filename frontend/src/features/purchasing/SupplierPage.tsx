import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect, Select } from '@/features/admin/shared'
import { NUMBER, plain } from '@/features/inventory/model'
import { download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { BankSection } from './BankSection'
import { STATUS_TONES, choices, days, optional, useSetup, type Address, type Contact, type Supplier, type SupplierPage as Results } from './model'

const WEEK = [0, 1, 2, 3, 4, 5, 6]

/** E132 : fiche d'un fournisseur (Achats, 3.1, 3.2 et 3.5). */
export function SupplierPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Supplier>(`purchasing/suppliers/${id}`)
  const s = found.data
  if (!establishmentId) return <AdminPage title={t('menu.purchasing.suppliers')} back="/fournisseurs"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={s?.name ?? t('menu.purchasing.suppliers')} back="/fournisseurs" loading={found.isPending} error={found.error}
      subtitle={s && <>{s.code} · <Badge tone={STATUS_TONES[s.status!]}>{t(`purchasing.statuses.${s.status}`)}</Badge></>}
      actions={s?.open_here && <LinkButton to={`/prix-fournisseurs?fournisseur=${s.id}`}>{t('purchasing.seeItems')}</LinkButton>}>
      {s && <Sheet key={s.id} supplier={s} />}
    </AdminPage>
  )
}

function Sheet({ supplier: s }: { supplier: Supplier }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const alive = s.status === 'actif' || s.status === 'bloque'
  const editable = alive && s.open_here && canHere('supplier.edit')
  return (
    <>
      {s.status === 'fusionne' && <p role="status">{t('purchasing.mergedInto')} <Link className="underline" to={`/fournisseurs/${s.merged_into_id}`}>{s.merged_into_name}</Link>.</p>}
      {s.status === 'bloque' && (
        <p role="status" className="rounded border border-red-200 bg-red-50 p-3 text-red-800">
          {t('purchasing.blocked', { reason: s.block_reason })} {s.block_invoices && t('purchasing.blockedInvoices')}
        </p>
      )}
      <Places supplier={s} alive={alive} />
      {/* La version dans la clé : après un enregistrement, chaque formulaire repart des valeurs gardées. */}
      <Identity key={`i${s.version}`} supplier={s} editable={editable} />
      <Contacts key={`c${s.version}`} supplier={s} editable={editable} />
      <Addresses supplier={s} editable={editable} />
      <Documents supplier={s} editable={editable} />
      {canHere('supplier.view_bank') && <BankSection supplier={s} editable={alive && s.open_here} />}
      {s.open_here && s.status !== 'fusionne' && <Life supplier={s} />}
    </>
  )
}

function useSave(supplier: Supplier, onDone?: () => void) {
  return useOrgMutation<Supplier, Record<string, unknown>>((changes) => ({
    path: `purchasing/suppliers/${supplier.id}`, method: 'PATCH', here: true, body: { version: supplier.version, ...changes },
  }), onDone)
}

function useAction(supplier: Supplier) {
  return useOrgMutation<Supplier, { name: string; body?: unknown }>(({ name, body }) => ({
    path: `purchasing/suppliers/${supplier.id}/${name}`, here: true, body: body ?? {},
  }))
}

function Places({ supplier: s, alive }: { supplier: Supplier; alive: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const action = useAction(s)
  return (
    <section className="space-y-3">
      <p>{s.establishments.length ? t('purchasing.places', { names: s.establishments.join(', ') }) : t('purchasing.noPlace')}</p>
      {!s.open_here && alive && <p>{t('purchasing.closedHere')}</p>}
      {alive && canHere('supplier.edit') && (
        <Button disabled={action.isPending} onClick={() => action.mutate({ name: s.open_here ? 'close' : 'open' })}>
          {t(s.open_here ? 'purchasing.closeHere' : 'purchasing.openHere')}
        </Button>
      )}
      <ErrorMessage error={action.error} />
    </section>
  )
}

function Identity({ supplier: s, editable }: { supplier: Supplier; editable: boolean }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const save = useSave(s)
  const [week, setWeek] = useState<number[]>(s.delivery_days)
  const [nif, ...others] = s.tax_identifiers
  if (setup.isPending) return null
  return (
    <section>
      <CardTitle>{t('purchasing.identity')}</CardTitle>
      <ErrorMessage error={setup.error} />
      <fieldset disabled={!editable} className="min-w-0">
        <Form pending={save.isPending || !editable} error={save.error} submit={t('purchasing.save')}
          onSubmit={(v) => save.mutate({
            name: v.name, category_id: v.category_id || null, payment_term_id: v.payment_term_id || null, currency: v.currency, language: v.language,
            tax_identifiers: [...(v.tax ? [{ type: nif?.type ?? 'NIF', value: v.tax }] : []), ...others],
            lead_time_days: days(v.lead_time_days), minimum_order: optional(v.minimum_order), notes: v.notes, delivery_days: week,
          })}>
          <Field name="name" label={t('purchasing.name')} defaultValue={s.name} maxLength={120} required />
          <Field name="tax" label={t('purchasing.taxId')} defaultValue={nif?.value} maxLength={100} />
          <Select name="category_id" label={t('purchasing.category')} defaultValue={s.category_id ?? ''}>
            <option value="">{t('purchasing.noChoice')}</option>
            {choices(setup.data?.categories, s.category_id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
          <Select name="payment_term_id" label={t('purchasing.term')} defaultValue={s.payment_term_id ?? ''}>
            <option value="">{t('purchasing.noChoice')}</option>
            {choices(setup.data?.terms, s.payment_term_id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
          <Select name="currency" label={t('purchasing.currency')} defaultValue={s.currency}>
            <option value="">{t('purchasing.sameCurrency')}</option>
            {setup.data?.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
          <LanguageSelect name="language" label={t('purchasing.language')} defaultValue={s.language} />
          <Field name="lead_time_days" type="number" min={0} max={365} label={t('purchasing.leadTime')} defaultValue={s.lead_time_days ?? ''} />
          <Field name="minimum_order" inputMode="decimal" pattern={NUMBER} label={t('purchasing.minimumOrder')} defaultValue={plain(s.minimum_order)} />
          <fieldset className="field min-w-0">
            <legend className="mb-1.5 text-sm font-medium text-neutral-700">{t('purchasing.deliveryDays')}</legend>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
              {WEEK.map((d) => (
                <label key={d} className="flex gap-2">
                  <input type="checkbox" checked={week.includes(d)} onChange={(e) => setWeek(e.target.checked ? [...week, d] : week.filter((x) => x !== d))} />
                  {t(`purchasing.weekdays.${d}`)}
                </label>
              ))}
            </div>
          </fieldset>
          <Field name="notes" label={t('purchasing.notes')} defaultValue={s.notes} maxLength={2000} />
        </Form>
      </fieldset>
    </section>
  )
}

function Contacts({ supplier: s, editable }: { supplier: Supplier; editable: boolean }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState<Contact[]>(s.contacts)
  const save = useSave(s)
  const set = (index: number, changes: Partial<Contact>) => setRows(rows.map((r, i) => (i === index ? { ...r, ...changes } : r)))
  if (!editable) {
    return (
      <section>
        <CardTitle>{t('purchasing.contacts')}</CardTitle>
        {rows.length === 0 && <p>{t('purchasing.noContact')}</p>}
        <ul className="divide-y">
          {rows.map((c, i) => <li key={i}>{[c.name, c.role, c.phone, c.email, c.is_primary && t('purchasing.primary')].filter(Boolean).join(' · ')}</li>)}
        </ul>
      </section>
    )
  }
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => setRows([...rows, { name: '', role: '', phone: '', email: '', is_primary: false }])}>{t('purchasing.addContact')}</Button>}>{t('purchasing.contacts')}</CardTitle>
      {rows.length === 0 && <p>{t('purchasing.noContact')}</p>}
      {rows.map((c, i) => (
        <fieldset key={i} className="form-grid min-w-0 border-t pt-4 first:border-0">
          <legend className="sr-only">{t('purchasing.contactNumber', { number: i + 1 })}</legend>
          <Field label={t('purchasing.contactName')} value={c.name} maxLength={100} onChange={(e) => set(i, { name: e.target.value })} />
          <Field label={t('purchasing.role')} value={c.role} maxLength={60} onChange={(e) => set(i, { role: e.target.value })} />
          <Field type="tel" label={t('purchasing.phone')} value={c.phone} maxLength={30} onChange={(e) => set(i, { phone: e.target.value })} />
          <Field type="email" label={t('purchasing.email')} value={c.email} onChange={(e) => set(i, { email: e.target.value })} />
          <div className="flex flex-wrap items-center gap-4 text-sm">
            <label className="flex gap-2">
              <input type="radio" name="primary" checked={!!c.is_primary} disabled={!c.email} onChange={() => setRows(rows.map((r, n) => ({ ...r, is_primary: n === i })))} /> {t('purchasing.primary')}
            </label>
            <Button aria-label={t('purchasing.removeNamed', { name: c.name || t('purchasing.contactNumber', { number: i + 1 }) })} onClick={() => setRows(rows.filter((_, n) => n !== i))}>{t('purchasing.remove')}</Button>
          </div>
        </fieldset>
      ))}
      <ErrorMessage error={save.error} />
      {(rows.length > 0 || s.contacts.length > 0) && <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate({ contacts: rows })}>{t('purchasing.save')}</Button>}
    </section>
  )
}

function Addresses({ supplier: s, editable }: { supplier: Supplier; editable: boolean }) {
  const { t } = useTranslation()
  const save = useSave(s)
  return (
    <section className="space-y-4">
      <CardTitle>{t('purchasing.addresses')}</CardTitle>
      {s.addresses.length === 0 && <p>{t('purchasing.noAddress')}</p>}
      <ul className="divide-y">
        {s.addresses.map((a, i) => (
          <li key={i} className="flex flex-wrap items-center justify-between gap-3">
            <span>{t(`purchasing.addressKinds.${a.kind}`)} · {[a.lines, a.city, a.country].filter(Boolean).join(', ')}</span>
            {editable && <Button disabled={save.isPending} aria-label={t('purchasing.removeNamed', { name: a.lines })} onClick={() => save.mutate({ addresses: s.addresses.filter((_, n) => n !== i) })}>{t('purchasing.remove')}</Button>}
          </li>
        ))}
      </ul>
      {editable && (
        // Le nombre d'adresses dans la clé : le formulaire se vide une fois l'adresse ajoutée.
        <Form key={s.addresses.length} pending={save.isPending} error={save.error} submit={t('purchasing.addAddress')}
          onSubmit={(v) => save.mutate({ addresses: [...s.addresses, v as unknown as Address] })}>
          <Select name="kind" label={t('purchasing.addressKind')}>
            {['siege', 'retrait', 'retours'].map((k) => <option key={k} value={k}>{t(`purchasing.addressKinds.${k}`)}</option>)}
          </Select>
          <Field name="lines" label={t('purchasing.address')} maxLength={300} required />
          <Field name="city" label={t('purchasing.city')} maxLength={100} />
          <Field name="country" label={t('purchasing.country')} maxLength={2} placeholder="CD" />
        </Form>
      )}
    </section>
  )
}

function Documents({ supplier: s, editable }: { supplier: Supplier; editable: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const context = { organisationId, establishmentId }
  const setup = useSetup()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const remove = useOrgMutation((id: string) => ({ path: `purchasing/supplier-documents/${id}`, method: 'DELETE', here: true }))
  async function add(form: HTMLFormElement) {
    const data = new FormData(form)
    if (!data.get('expires_on')) data.delete('expires_on')
    setBusy(true)
    setError(null)
    try {
      await upload(`purchasing/suppliers/${s.id}/documents`, context, data)
      form.reset()
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (failure) {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="space-y-4">
      <CardTitle>{t('purchasing.documents')}</CardTitle>
      {s.documents.length === 0 && <p>{t('purchasing.noDocument')}</p>}
      <ul className="divide-y">
        {s.documents.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center justify-between gap-3">
            <p className="flex flex-wrap items-center gap-2">
              <strong>{d.name}</strong>
              {d.expires_on && <span className="text-sm text-neutral-600">{t('purchasing.expires', { date: showDates(d.expires_on) })}</span>}
              {d.expires_on && setup.data && d.expires_on < setup.data.today && <Badge tone="critical">{t('purchasing.expired')}</Badge>}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button aria-label={t('purchasing.downloadNamed', { name: d.name })} onClick={() => { setError(null); download(`purchasing/supplier-documents/${d.id}`, context).catch(setError) }}>{t('purchasing.download')}</Button>
              {editable && (
                <Button disabled={remove.isPending} aria-label={t('purchasing.removeNamed', { name: d.name })}
                  onClick={() => { if (window.confirm(t('purchasing.confirmDocument', { name: d.name }))) remove.mutate(d.id) }}>{t('purchasing.remove')}</Button>
              )}
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={error ?? remove.error} />
      {editable && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); void add(e.currentTarget) }}>
          <Field name="name" label={t('purchasing.documentName')} placeholder={t('purchasing.documentExample')} maxLength={100} required />
          <Field name="expires_on" type="date" label={t('purchasing.expiresOn')} />
          <Field name="file" type="file" accept="application/pdf,image/jpeg,image/png" label={t('purchasing.file')} required />
          <Button type="submit" disabled={busy}>{t('purchasing.addDocument')}</Button>
        </form>
      )}
    </section>
  )
}

/** Bloquer, archiver, fusionner : un fournisseur ne se supprime jamais (RG-FOU-01). */
function Life({ supplier: s }: { supplier: Supplier }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const action = useAction(s)
  const mayBlock = canHere('supplier.block')
  const mayArchive = canHere('supplier.archive')
  const mayMerge = canHere('supplier.merge') && s.status === 'actif'
  if (!mayBlock && !mayArchive && !mayMerge) return null
  return (
    <section className="space-y-4">
      <CardTitle>{t('purchasing.life')}</CardTitle>
      {mayBlock && s.status === 'actif' && (
        <Form pending={action.isPending} error={null} submit={t('purchasing.block')}
          onSubmit={(v) => action.mutate({ name: 'block', body: { reason: v.reason, invoices: v.invoices === 'on' } })}>
          <Field name="reason" label={t('purchasing.blockReason')} maxLength={200} required />
          <label className="flex gap-2 text-sm"><input type="checkbox" name="invoices" /> {t('purchasing.blockInvoices')}</label>
        </Form>
      )}
      <div className="flex flex-wrap gap-2">
        {mayBlock && s.status === 'bloque' && <Button disabled={action.isPending} onClick={() => action.mutate({ name: 'unblock' })}>{t('purchasing.unblock')}</Button>}
        {mayArchive && s.status === 'actif' && (
          <Button disabled={action.isPending} onClick={() => { if (window.confirm(t('purchasing.confirmArchive', { name: s.name }))) action.mutate({ name: 'archive' }) }}>{t('purchasing.archive')}</Button>
        )}
        {mayArchive && s.status === 'archive' && <Button disabled={action.isPending} onClick={() => action.mutate({ name: 'reactivate' })}>{t('purchasing.reactivate')}</Button>}
      </div>
      <ErrorMessage error={action.error} />
      {mayMerge && <Merge supplier={s} busy={action.isPending} onMerge={(id) => action.mutate({ name: 'merge', body: { duplicate_id: id } })} />}
    </section>
  )
}

function Merge({ supplier: s, busy, onMerge }: { supplier: Supplier; busy: boolean; onMerge: (id: string) => void }) {
  const { t } = useTranslation()
  const [q, setQ] = useState('')
  const found = useHereQuery<Results>(`purchasing/suppliers?${new URLSearchParams({ q, everywhere: '1', archived: '1', page: '1' })}`, q.trim().length > 1)
  const rows = q.trim().length > 1 ? (found.data?.results ?? []).filter((r) => r.id !== s.id) : []
  return (
    <details>
      <summary className="cursor-pointer font-medium">{t('purchasing.merge')}</summary>
      <div className="space-y-3 pt-3">
        <p className="text-sm text-neutral-600">{t('purchasing.mergeHelp')}</p>
        <Field type="search" label={t('purchasing.search')} value={q} onChange={(e) => setQ(e.target.value)} />
        <ErrorMessage error={found.error} />
        <ul className="space-y-2">
          {rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-3">
              <span>{r.name} ({r.code})</span>
              <Button variant="danger" disabled={busy} onClick={() => { if (window.confirm(t('purchasing.confirmMerge', { other: r.name, name: s.name }))) onMerge(r.id) }}>
                {t('purchasing.mergeAction', { name: r.name })}
              </Button>
            </li>
          ))}
        </ul>
      </div>
    </details>
  )
}

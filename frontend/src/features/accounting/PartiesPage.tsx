import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { PARTY_KINDS, postable, useAccounts, type Party, type PartyPage } from './model'
import { LedgerFrame } from './shared'

/** Tiers : le détail des comptes collectifs (Comptabilité, 8.1). */
export function PartiesPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  const list = useHereQuery<PartyPage>(`accounting/third-parties?${query}`)
  const [creating, setCreating] = useState(false)
  const filter = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  return (
    <LedgerFrame title={t('menu.accounting.parties')} help={t('accounting.party.help')} loading={!!establishmentId && list.isPending} error={list.error}
      actions={canHere('third_party.manage') && !creating && <Button variant="primary" onClick={() => setCreating(true)}>{t('accounting.party.new')}</Button>}>
      {() => (
        <>
          {creating && <section><CardTitle action={<Button onClick={() => setCreating(false)}>{t('common.cancel')}</Button>}>{t('accounting.party.new')}</CardTitle><CreateForm onDone={() => setCreating(false)} /></section>}
          <Field type="search" label={t('accounting.party.search')} value={params.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
          {list.data?.results.length === 0 && <p>{t(params.get('search') ? 'accounting.party.noMatch' : 'accounting.party.none')}</p>}
          <ul className="divide-y">{list.data?.results.map((row) => <Line key={row.id} row={row} />)}</ul>
          {(page > 1 || list.data?.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => filter('page', String(page - 1))}>{t('common.previous')}</Button>
              <Button disabled={!list.data?.next} onClick={() => filter('page', String(page + 1))}>{t('common.next')}</Button>
            </div>
          )}
        </>
      )}
    </LedgerFrame>
  )
}

function KindSelect({ value }: { value?: string }) {
  const { t } = useTranslation()
  return (
    <Select name="kind" label={t('accounting.party.kind')} defaultValue={value ?? 'fournisseur'}>
      {PARTY_KINDS.map((k) => <option key={k} value={k}>{t(`accounting.party.kinds.${k}`)}</option>)}
    </Select>
  )
}

function Line({ row }: { row: Party }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const save = useOrgMutation<Party, Record<string, unknown>>((body) => ({ path: `accounting/third-parties/${row.id}`, method: 'PATCH', here: true, body: { version: row.version, ...body } }), () => setEditing(false))
  const live = row.status === 'actif'
  return (
    <li className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="flex flex-wrap items-center gap-2"><strong>{row.code}</strong> <span>{row.name}</span> {!live && <Badge>{t('accounting.journal.archived')}</Badge>}</p>
          <p className="text-sm text-neutral-600">{t(`accounting.party.kinds.${row.kind}`)} · {row.account_number} {row.account_label}</p>
        </div>
        {canHere('third_party.manage') && (
          <div className="flex gap-2">
            <LinkButton aria-label={t('accounting.party.openLinesNamed', { name: row.name })} to={`/lettrage?account=${row.account_id}&third_party=${row.id}`}>{t('accounting.party.openLines')}</LinkButton>
            {live && <Button aria-label={t('accounting.party.editNamed', { name: row.name })} onClick={() => setEditing(!editing)}>{t('accounting.edit')}</Button>}
            <Button disabled={save.isPending} aria-label={t(live ? 'accounting.party.archiveNamed' : 'accounting.party.restoreNamed', { name: row.name })} onClick={() => save.mutate({ status: live ? 'archive' : 'actif' })}>{t(live ? 'accounting.journal.archive' : 'accounting.journal.restore')}</Button>
          </div>
        )}
      </div>
      {editing
        ? (
          <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={(v) => save.mutate({ name: v.name, kind: v.kind })}>
            <Field name="name" label={t('accounting.party.name')} defaultValue={row.name} maxLength={200} required />
            <KindSelect value={row.kind} />
          </Form>
        )
        : <ErrorMessage error={save.error} />}
    </li>
  )
}

function CreateForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts()
  const choices = (accounts.data ?? []).filter((a) => a.is_control && postable(a))
  const save = useOrgMutation<Party, Record<string, string>>((v) => ({ path: 'accounting/third-parties', here: true, body: v }), onDone)
  if (accounts.data && choices.length === 0) return <p>{t('accounting.party.noAccount')}</p>
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.party.create')} onSubmit={save.mutate}>
      <KindSelect />
      <Select name="account_id" label={t('accounting.party.account')} defaultValue="" required>
        <option value="" disabled>{t('accounting.choose')}</option>
        {choices.map((a) => <option key={a.id} value={a.id}>{a.number} {a.label}</option>)}
      </Select>
      <Field name="code" label={t('accounting.party.code')} maxLength={20} required />
      <Field name="name" label={t('accounting.party.name')} maxLength={200} required />
    </Form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { plain } from '@/features/shell/nav'
import { ImportPanel } from './ImportPanel'
import { ACCOUNT_TONES, CLASSES, useAccounts, type Account } from './model'
import { LedgerFrame } from './shared'

const FLAGS = ['is_control', 'is_matchable', 'is_reconcilable', 'is_reserved'] as const
const AXES = ['evenement', 'immobilisation'] as const

/** E152 : plan de comptes par classe, recherche, sous-comptes et réglages (Comptabilité, 4.2). */
export function AccountsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const accounts = useAccounts()
  const [q, setQ] = useState('')
  const [archived, setArchived] = useState(false)
  const [panel, setPanel] = useState<'create' | 'import' | null>(null)
  const wanted = plain(q.trim())
  const rows = (accounts.data ?? []).filter((r) => (archived || r.status !== 'archive') && (!wanted || r.number.startsWith(wanted) || plain(r.label).includes(wanted)))
  const close = <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
  return (
    <LedgerFrame title={t('menu.accounting.accounts')} loading={accounts.isPending} error={accounts.error}
      actions={!panel && (
        <>
          {canHere('ledger.manage') && <Button onClick={() => setPanel('import')}>{t('accounting.import.open')}</Button>}
          {canHere('account.create') && <Button variant="primary" onClick={() => setPanel('create')}>{t('accounting.account.new')}</Button>}
        </>
      )}>
      {() => (
        <>
          {panel === 'import' && <section><CardTitle action={close}>{t('accounting.import.title')}</CardTitle><ImportPanel /></section>}
          {panel === 'create' && <section><CardTitle action={close}>{t('accounting.account.new')}</CardTitle><CreateForm onDone={() => setPanel(null)} /></section>}
          <Field type="search" label={t('accounting.account.search')} placeholder={t('accounting.account.searchHint')} value={q} onChange={(e) => setQ(e.target.value)} />
          <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('accounting.account.showArchived')}</label>
          {rows.length === 0 && <p>{t(wanted ? 'accounting.account.noMatch' : 'accounting.account.none')}</p>}
          {CLASSES.map((digit) => {
            const own = rows.filter((r) => r.number[0] === digit)
            return own.length > 0 && <ClassBlock key={digit} digit={digit} rows={own} open={!!wanted} />
          })}
        </>
      )}
    </LedgerFrame>
  )
}

/** Une classe repliée n'affiche rien : un plan complet compte plus de mille lignes. */
function ClassBlock({ digit, rows, open }: { digit: string; rows: Account[]; open: boolean }) {
  const { t } = useTranslation()
  const [shown, setShown] = useState(false)
  return (
    <details open={open || shown} onToggle={(e) => { if (!open) setShown(e.currentTarget.open) }} className="card">
      <summary className="cursor-pointer font-semibold">{digit}. {t(`accounting.classes.${digit}`)} <span className="font-normal text-neutral-600">({rows.length})</span></summary>
      {(open || shown) && <ul className="mt-3 divide-y">{rows.map((row) => <Line key={row.id} row={row} />)}</ul>}
    </details>
  )
}

function Line({ row }: { row: Account }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const values = { name: `${row.number} ${row.label}` }
  const status = useOrgMutation<Account, string>((value) => ({ path: `accounting/accounts/${row.id}/status`, here: true, body: { version: row.version, status: value } }))
  const facts = [
    t(`accounting.natures.${row.nature}`),
    ...FLAGS.filter((f) => row[f]).map((f) => t(`accounting.account.${f}`)),
    ...(row.currency ? [row.currency] : []),
    ...row.required_axes.map((a) => t(`accounting.axes.${a}`)),
  ]
  return (
    <li className="space-y-2 py-2" style={{ paddingLeft: `${(row.number.length - 2) * 0.75}rem` }}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2">
            <strong className="tabular-nums">{row.number}</strong> <span>{row.label}</span>
            {!row.is_standard && <Badge tone="info">{t('accounting.account.own')}</Badge>}
            {row.subdivided && <Badge>{t('accounting.account.subdivided')}</Badge>}
            {row.status !== 'actif' && <Badge tone={ACCOUNT_TONES[row.status!]}>{t(`accounting.account.statuses.${row.status}`)}</Badge>}
          </p>
          <p className="text-sm text-neutral-600">{facts.join(' · ')}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {canHere('account.edit') && row.status !== 'archive' && <Button aria-label={t('accounting.account.editNamed', values)} onClick={() => setEditing(!editing)}>{t('accounting.edit')}</Button>}
          {editing && canHere('account.archive') && (row.status === 'actif' ? ['ferme', 'archive'] : ['archive']).map((value) => (
            <Button key={value} disabled={status.isPending} onClick={() => status.mutate(value)}>{t(`accounting.account.set.${value}`)}</Button>
          ))}
          {canHere('account.archive') && row.status !== 'actif' && <Button disabled={status.isPending} aria-label={t('accounting.account.restoreNamed', values)} onClick={() => status.mutate('actif')}>{t('accounting.account.set.actif')}</Button>}
        </div>
      </div>
      <ErrorMessage error={status.error} />
      {editing && row.status !== 'archive' && <EditForm key={row.version} row={row} onDone={() => setEditing(false)} />}
    </li>
  )
}

const read = (v: Record<string, string>) => ({
  ...Object.fromEntries(FLAGS.map((f) => [f, v[f] === 'on'])),
  currency: v.currency.trim().toUpperCase(),
  required_axes: AXES.filter((a) => v[a] === 'on'),
})

function Options({ row }: { row?: Account }) {
  const { t } = useTranslation()
  return (
    <>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t('accounting.account.options')}</legend>
        {FLAGS.map((f) => <label key={f} className="flex gap-2 text-sm"><input type="checkbox" name={f} defaultChecked={row?.[f]} /> {t(`accounting.account.${f}Help`)}</label>)}
        {AXES.map((a) => <label key={a} className="flex gap-2 text-sm"><input type="checkbox" name={a} defaultChecked={row?.required_axes.includes(a)} /> {t(`accounting.axes.${a}Help`)}</label>)}
      </fieldset>
      <Field name="currency" label={t('accounting.account.currency')} placeholder={t('accounting.account.currencyHint')} defaultValue={row?.currency} maxLength={3} />
    </>
  )
}

function EditForm({ row, onDone }: { row: Account; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<Account, Record<string, string>>((v) => ({
    path: `accounting/accounts/${row.id}`, method: 'PATCH', here: true, body: { version: row.version, ...read(v), ...(row.is_standard ? {} : { label: v.label }) },
  }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate}>
      {row.is_standard ? <p className="text-sm text-neutral-600">{t('accounting.account.locked')}</p> : <Field name="label" label={t('accounting.account.label')} defaultValue={row.label} maxLength={200} required />}
      <Options row={row} />
    </Form>
  )
}

/** Sans réglage saisi, le nouveau compte reprend ceux du compte qu'il prolonge. */
function CreateForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts()
  const [number, setNumber] = useState('')
  const parent = [...(accounts.data ?? [])].filter((r) => number.length > r.number.length && number.startsWith(r.number)).pop()
  const save = useOrgMutation<Account, Record<string, string>>((v) => ({ path: 'accounting/accounts', here: true, body: { number: v.number, label: v.label } }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.account.create')} onSubmit={save.mutate}>
      <Field name="number" label={t('accounting.account.number')} inputMode="numeric" pattern="[1-8][0-9]{1,11}" maxLength={12} value={number} onChange={(e) => setNumber(e.target.value.trim())} required />
      <Field name="label" label={t('accounting.account.label')} maxLength={200} required />
      <p role="status" className="text-sm text-neutral-600">
        {parent ? t('accounting.account.extends', { name: `${parent.number} ${parent.label}` }) : t('accounting.account.extendsHelp')}
      </p>
    </Form>
  )
}

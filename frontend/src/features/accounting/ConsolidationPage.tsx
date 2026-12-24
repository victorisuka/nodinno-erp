import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { PartyField } from './EntryEditor'
import { decimalsOf, figure, useAccounts, type ConsolidatedLine, type Consolidation, type ConsolidationList, type ConsolidationRow } from './model'
import { DownloadButton } from './shared'

/** E173 : plusieurs sociétés additionnées dans une monnaie, pour la gestion (Comptabilité, 13.4). */
export function ConsolidationsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const navigate = useNavigate()
  const found = useHereQuery<ConsolidationList | undefined>('accounting/consolidations')
  const [adding, setAdding] = useState(false)
  const title = t('menu.accounting.consolidation')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  const may = canHere('consolidation.manage')
  const several = (data?.companies.length ?? 0) > 1
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error} actions={may && several && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('accounting.group.new')}</Button>}>
      {found.isSuccess && !data && <p>{t('accounting.entry.inactive')}</p>}
      {data && (
        <>
          <p className="text-sm text-neutral-600">{t('accounting.group.help')}</p>
          {!several && <p>{t('accounting.group.alone')}</p>}
          {adding && <GroupForm data={data} onDone={(made) => navigate(`/consolidation/${made.id}`)} onCancel={() => setAdding(false)} />}
          <section>
            <CardTitle>{t('accounting.group.list')}</CardTitle>
            {data.consolidations.length === 0 && <p>{t('accounting.group.none')}</p>}
            <ul className="divide-y">
              {data.consolidations.map((c) => (
                <li key={c.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <Link className="font-semibold underline" to={`/consolidation/${c.id}`}>{c.label}</Link>
                  <span className="text-sm text-neutral-600">{showDates(t('accounting.group.facts', { start: c.starts_on, end: c.ends_on, currency: c.currency, count: c.member_ids.length }))}</span>
                </li>
              ))}
            </ul>
          </section>
          {several && <Parties data={data} editable={may} />}
        </>
      )}
    </AdminPage>
  )
}

function GroupForm({ data, row, onDone, onCancel }: { data: ConsolidationList; row?: ConsolidationRow; onDone: (row: ConsolidationRow) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const [form, setForm] = useState({
    label: row?.label ?? '', start: row?.starts_on ?? `${data.today.slice(0, 4)}-01-01`, end: row?.ends_on ?? data.today,
    currency: row?.currency ?? data.companies.find((c) => c.ledger_id === data.home)?.currency ?? '', members: row?.member_ids ?? data.companies.map((c) => c.ledger_id),
  })
  const set = (part: Partial<typeof form>) => setForm({ ...form, ...part })
  const save = useOrgMutation<ConsolidationRow>(() => ({
    path: `accounting/consolidations${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { label: form.label, starts_on: form.start, ends_on: form.end, currency: form.currency.trim().toUpperCase(), member_ids: form.members, ...(row ? { version: row.version } : {}) },
  }), onDone)
  return (
    <form className="space-y-4 rounded border border-neutral-200 p-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label={t('accounting.group.name')} value={form.label} maxLength={100} onChange={(e) => set({ label: e.target.value })} required />
        <Field type="date" label={t('accounting.from')} value={form.start} onChange={(e) => set({ start: e.target.value })} required />
        <Field type="date" label={t('accounting.to')} value={form.end} max={data.today} onChange={(e) => set({ end: e.target.value })} required />
        <Field label={t('accounting.group.currency')} value={form.currency} maxLength={3} onChange={(e) => set({ currency: e.target.value })} required />
      </div>
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-neutral-700">{t('accounting.group.companies')}</legend>
        {data.companies.map((c) => (
          <label key={c.ledger_id} className="flex gap-2 text-sm">
            <input type="checkbox" checked={form.members.includes(c.ledger_id)} disabled={c.ledger_id === data.home}
              onChange={(e) => set({ members: e.target.checked ? [...form.members, c.ledger_id] : form.members.filter((m) => m !== c.ledger_id) })} /> {c.name} ({c.currency})
          </label>
        ))}
      </fieldset>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={save.isPending || form.members.length < 2}>{t('accounting.save')}</Button>
        <Button onClick={onCancel}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

/** Les tiers qui sont en fait une autre société du groupe : c'est par eux que se trouvent les éliminations. */
function Parties({ data, editable }: { data: ConsolidationList; editable: boolean }) {
  const { t } = useTranslation()
  const others = data.companies.filter((c) => c.ledger_id !== data.home)
  const accounts = useAccounts(editable)
  const controls = accounts.data?.filter((a) => a.is_control && a.status === 'actif') ?? []
  const [chosen, setChosen] = useState({ account: '', company: others[0]?.ledger_id ?? '' })
  const [party, setParty] = useState({ party: '', partyId: '' })
  const account = controls.find((a) => a.id === chosen.account) ?? controls[0]
  const link = useOrgMutation(() => ({ path: 'accounting/group-parties', here: true, body: { third_party_id: party.partyId, ledger_id: chosen.company } }), () => setParty({ party: '', partyId: '' }))
  const unlink = useOrgMutation<void, string>((id) => ({ path: `accounting/group-parties/${id}`, method: 'DELETE', here: true }))
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.group.parties')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.group.partiesHelp')}</p>
      <ul className="divide-y text-sm">
        {data.parties.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span>{t('accounting.group.partyIs', { account: p.account, name: p.name, company: p.company })}</span>
            {editable && <Button aria-label={t('accounting.group.unlinkNamed', { name: p.name })} disabled={unlink.isPending} onClick={() => unlink.mutate(p.id)}>{t('accounting.entry.remove')}</Button>}
          </li>
        ))}
      </ul>
      {editable && account && (
        <form className="grid items-end gap-3 sm:grid-cols-4" onSubmit={(e) => { e.preventDefault(); link.mutate(undefined) }}>
          <Select label={t('accounting.group.account')} value={account.id} onChange={(e) => { setChosen({ ...chosen, account: e.target.value }); setParty({ party: '', partyId: '' }) }}>
            {controls.map((a) => <option key={a.id} value={a.id}>{a.number} {a.label}</option>)}
          </Select>
          <PartyField line={party} account={account} onChange={setParty} />
          <Select label={t('accounting.group.isCompany')} value={chosen.company} onChange={(e) => setChosen({ ...chosen, company: e.target.value })}>
            {others.map((c) => <option key={c.ledger_id} value={c.ledger_id}>{c.name}</option>)}
          </Select>
          <Button type="submit" variant="secondary" disabled={link.isPending || !party.partyId}>{t('accounting.group.link')}</Button>
        </form>
      )}
      <ErrorMessage error={accounts.error ?? link.error ?? unlink.error} />
    </section>
  )
}

const VIEWS = ['bilan', 'resultat', 'exploitation', 'eliminations'] as const

export function ConsolidationDetailPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [view, setView] = useState<(typeof VIEWS)[number]>('bilan')
  const [editing, setEditing] = useState(false)
  const found = useHereQuery<Consolidation>(`accounting/consolidations/${id}`)
  const list = useHereQuery<ConsolidationList>('accounting/consolidations', canHere('consolidation.manage'))
  const remove = useOrgMutation(() => ({ path: `accounting/consolidations/${id}`, method: 'DELETE', here: true }), () => navigate('/consolidation'))
  const row = found.data
  const may = canHere('consolidation.manage')
  const own = list.data?.consolidations.find((c) => c.id === id)
  return (
    <AdminPage title={row?.label ?? t('menu.accounting.consolidation')} subtitle={row && showDates(t('accounting.group.period', { start: row.starts_on, end: row.ends_on, currency: row.currency }))} back="/consolidation" loading={found.isPending} error={found.error}
      actions={row && <DownloadButton path={`accounting/consolidations/${id}/file`} label={t('accounting.group.download')} />}>
      {row && editing && own && <GroupForm data={list.data!} row={own} onDone={() => setEditing(false)} onCancel={() => setEditing(false)} />}
      {row && !editing && (
        <>
          <section className="space-y-3">
            <p className="text-sm text-neutral-600">{t('accounting.group.notLegal')}</p>
            {row.problems.map((p, i) => <p key={i} role="alert" className="text-sm"><Badge tone="warning">{t('accounting.checks.warning')}</Badge> {t('accounting.group.problem', { company: p.company, detail: p.detail })}</p>)}
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr>{(['company', 'currency', 'closing', 'average', 'conversion'] as const).map((c, i) => <th key={c} className={`px-2 py-2 ${i > 1 ? 'text-right' : 'text-left'}`}>{t(`accounting.group.columns.${c}`)}</th>)}</tr></thead>
                <tbody>
                  {row.members.map((m) => (
                    <tr key={m.ledger_id} className="border-t">
                      <td className="px-2 py-2">{m.name}</td><td className="px-2 py-2">{m.currency}</td>
                      {[m.closing, m.average].map((r, i) => <td key={i} className="px-2 py-2 text-right tabular-nums">{Number(r).toLocaleString('fr-FR', { maximumFractionDigits: 8 })}</td>)}
                      <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{amount(m.conversion, row.currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {may && (
              <div className="flex flex-wrap gap-2">
                <Button disabled={!own} onClick={() => setEditing(true)}>{t('accounting.edit')}</Button>
                <Button disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.group.removeConfirm'))) remove.mutate(undefined) }}>{t('accounting.group.remove')}</Button>
              </div>
            )}
            <ErrorMessage error={remove.error ?? list.error} />
          </section>
          <div className="flex flex-wrap gap-2">
            {VIEWS.map((v) => <button key={v} type="button" aria-pressed={view === v} className="tab min-h-11" onClick={() => setView(v)}>{t(`accounting.group.views.${v}`)}{v === 'eliminations' && row.proposals.length > 0 && ` (${row.proposals.length})`}</button>)}
          </div>
          {view === 'bilan' && <><Lines title={t('accounting.group.assets')} rows={row.assets} data={row} /><Lines title={t('accounting.group.liabilities')} rows={row.liabilities} data={row} /><p>{t('accounting.group.conversionTotal', { amount: amount(row.conversion, row.currency) })}</p></>}
          {view === 'resultat' && <Lines title={t('accounting.group.views.resultat')} rows={row.income} data={row} />}
          {view === 'exploitation' && <Lines title={t('accounting.group.views.exploitation')} data={row} rows={row.hotel.map((h) => ({ ...h, label: t(`accounting.hotel.totals.${h.code}`), kind: h.code === 'net' ? 'total_general' : 'poste', eliminated: '' }))} />}
          {view === 'eliminations' && <Eliminations data={row} editable={may} />}
        </>
      )}
    </AdminPage>
  )
}

function Lines({ title, rows, data }: { title: string; rows: ConsolidatedLine[]; data: Consolidation }) {
  const { t } = useTranslation()
  const eliminated = rows.some((r) => Number(r.eliminated) !== 0)
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  const shown = rows.filter((r) => r.kind !== 'poste' || Number(r.total) !== 0 || r.values.some((v) => Number(v) !== 0))
  return (
    <section>
      <CardTitle>{title}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              <th className="px-2 py-2 text-left">{t('accounting.group.columns.line')}</th>
              {data.members.map((m) => <th key={m.ledger_id} className="px-2 py-2 text-right">{m.name}</th>)}
              {eliminated && <th className="px-2 py-2 text-right">{t('accounting.group.columns.eliminated')}</th>}
              <th className="px-2 py-2 text-right">{t('accounting.group.columns.total', { currency: data.currency })}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i} className={`border-t ${r.kind === 'poste' ? '' : 'bg-neutral-50 font-semibold'}`}>
                <td className="min-w-48 px-2 py-2">{r.label}</td>
                {r.values.map((v, k) => <td key={k} className={cell}>{figure(v, decimalsOf(v))}</td>)}
                {eliminated && <td className={cell}>{figure(r.eliminated, decimalsOf(r.eliminated))}</td>}
                <td className={`${cell} font-semibold`}>{figure(r.total, decimalsOf(r.total))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Eliminations({ data, editable }: { data: Consolidation; editable: boolean }) {
  const { t } = useTranslation()
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const path = `accounting/consolidations/${data.id}/eliminations`
  const confirm = useOrgMutation<void, Record<string, string>>((body) => ({ path, here: true, body }))
  const back = useOrgMutation<void, string>((id) => ({ path: `${path}/${id}`, method: 'DELETE', here: true }))
  const money = (value: string) => amount(value, data.currency)
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.group.views.eliminations')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.group.eliminationsHelp')}</p>
      {data.proposals.length === 0 && data.eliminations.length === 0 && <p>{t('accounting.group.noElimination')}</p>}
      <ErrorMessage error={confirm.error ?? back.error} />
      <ul className="divide-y">
        {data.proposals.map((p) => {
          const key = `${p.kind}-${p.creditor_id}-${p.debtor_id}`
          const apart = Number(p.gap) !== 0
          return (
            <li key={key} className="space-y-3 py-3">
              <p><strong>{t(`accounting.group.kinds.${p.kind}`)}</strong> · {t('accounting.group.between', { creditor: p.creditor, given: money(p.creditor_amount), debtor: p.debtor, taken: money(p.debtor_amount) })}</p>
              {Number(p.amount) === 0 ? <p className="text-sm">{t('accounting.group.oneSided')}</p> : (
                <>
                  <p className="text-sm">{t('accounting.group.toEliminate', { amount: money(p.amount) })} {apart && <Badge tone="warning">{t('accounting.group.gap', { amount: money(p.gap) })}</Badge>}</p>
                  {editable && (
                    <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); confirm.mutate({ kind: p.kind, creditor_id: p.creditor_id, debtor_id: p.debtor_id, reason: reasons[key] ?? '' }) }}>
                      {apart && <Field label={t('accounting.group.reason')} maxLength={300} value={reasons[key] ?? ''} onChange={(e) => setReasons({ ...reasons, [key]: e.target.value })} required />}
                      <Button type="submit" disabled={confirm.isPending}>{t('accounting.group.eliminate')}</Button>
                    </form>
                  )}
                </>
              )}
            </li>
          )
        })}
        {data.eliminations.map((e) => (
          <li key={e.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="space-y-1 text-sm">
              <p className="flex flex-wrap items-center gap-2 text-base"><strong>{t(`accounting.group.kinds.${e.kind}`)}</strong> <span className="tabular-nums">{money(e.amount)}</span> <Badge tone={e.stale ? 'warning' : 'good'}>{t(e.stale ? 'accounting.group.stale' : 'accounting.group.eliminated')}</Badge></p>
              <p className="text-neutral-600">{e.creditor} · {e.debtor}{Number(e.gap) !== 0 && ` · ${t('accounting.group.gap', { amount: money(e.gap) })} : ${e.reason}`}</p>
            </div>
            {editable && <Button disabled={back.isPending} aria-label={t('accounting.group.restoreNamed', { kind: t(`accounting.group.kinds.${e.kind}`) })} onClick={() => back.mutate(e.id)}>{t('accounting.group.restore')}</Button>}
          </li>
        ))}
      </ul>
    </section>
  )
}

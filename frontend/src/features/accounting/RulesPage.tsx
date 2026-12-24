import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { findAccount, needsDepartment } from './draft'
import {
  RULE_TONES, decimalsOf, figure, isDraftRule, postable, useAccounts, useDepartments,
  type Account, type Department, type PostingRule, type RuleReport, type RuleSetup, type RuleTrial, type RuleVersion,
} from './model'
import { NaturesSection } from './NaturesSection'
import { LedgerFrame } from './shared'

type Data = { setup: RuleSetup; accounts: Account[]; departments: Department[] }

/** E156 : règles qui transforment une pièce en écriture (Comptabilité, 6.3). */
export function RulesPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const rules = useHereQuery<PostingRule[]>('accounting/posting-rules')
  const setup = useHereQuery<RuleSetup>('accounting/posting-rules/setup')
  const accounts = useAccounts()
  const departments = useDepartments()
  const all = [rules, setup, accounts, departments]
  const [creating, setCreating] = useState(false)
  const [todo, setTodo] = useState(false)
  const [report, setReport] = useState<{ action: string; rows: RuleReport[] } | null>(null)
  const propose = useOrgMutation<{ created: number; completed: number }>(() => ({ path: 'accounting/posting-rules/defaults', here: true, body: {} }), () => setReport(null))
  const many = useOrgMutation<RuleReport[], string>((action) => ({ path: `accounting/posting-rules/${action}`, here: true, body: {} }))
  const run = (action: string) => many.mutate(action, { onSuccess: (rows) => setReport({ action, rows }) })
  const mayEdit = canHere('posting_rule.edit')
  const mayPublish = canHere('posting_rule.publish')
  const data = setup.data && accounts.data && departments.data && { setup: setup.data, accounts: accounts.data, departments: departments.data.filter((d) => d.status === 'actif') }
  const drafts = (rules.data ?? []).filter((r) => r.versions.some(isDraftRule))
  const tested = drafts.filter((r) => r.versions[0].status === 'testee')
  const shown = todo ? drafts : (rules.data ?? [])
  const kinds = (setup.data?.kinds ?? []).map((k) => ({ ...k, rules: shown.filter((r) => r.kind === k.code) })).filter((k) => k.rules.length > 0)
  const refused = report?.rows.filter((r) => r.message) ?? []
  const busy = propose.isPending || many.isPending
  return (
    <LedgerFrame title={t('menu.accounting.rules')} help={t('accounting.rule.help')} loading={!!establishmentId && all.some((q) => q.isPending)} error={all.find((q) => q.error)?.error}
      actions={mayEdit && !creating && (
        <>
          <Button onClick={() => setCreating(true)}>{t('accounting.rule.new')}</Button>
          <Button variant={rules.data?.length ? undefined : 'primary'} disabled={busy} onClick={() => propose.mutate(undefined)}>{t('accounting.rule.propose')}</Button>
        </>
      )}>
      {() => data && (
        <>
          <NaturesSection />
          <ErrorMessage error={propose.error ?? many.error} />
          {propose.data && <p role="status" className="text-sm">{t('accounting.rule.proposed', propose.data)}</p>}
          {creating && <CreatePanel data={data} onDone={() => setCreating(false)} />}
          {rules.data?.length === 0 && <p>{t('accounting.rule.none')}</p>}
          {drafts.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="warning">{t('accounting.rule.draftCount', { count: drafts.length })}</Badge>
              {mayEdit && <Button disabled={busy} onClick={() => run('test')}>{t('accounting.rule.testAll')}</Button>}
              {mayPublish && tested.length > 0 && <Button variant="primary" disabled={busy} onClick={() => { if (window.confirm(t('accounting.rule.publishAllConfirm', { count: tested.length }))) run('publish') }}>{t('accounting.rule.publishAll', { count: tested.length })}</Button>}
              <label className="flex gap-2 text-sm"><input type="checkbox" checked={todo} onChange={(e) => setTodo(e.target.checked)} /> {t('accounting.rule.onlyDrafts')}</label>
            </div>
          )}
          {report && (
            <section className="space-y-2">
              <CardTitle action={<Button onClick={() => setReport(null)}>{t('common.close')}</Button>}>{t(`accounting.rule.done.${report.action}`, { count: report.rows.length - refused.length })}</CardTitle>
              {refused.length > 0 && <ul className="divide-y text-sm">{refused.map((r) => <li key={r.id} className="py-2"><strong>{r.name}</strong> {r.message}</li>)}</ul>}
            </section>
          )}
          {kinds.map((k) => (
            <section key={k.code}>
              <CardTitle>{k.label}</CardTitle>
              <ul className="divide-y">{k.rules.map((r) => <RuleRow key={r.id} rule={r} data={data} />)}</ul>
            </section>
          ))}
        </>
      )}
    </LedgerFrame>
  )
}

function useConditions(setup: RuleSetup) {
  const { t } = useTranslation()
  const find = (rows: { code: string; name: string }[], code: string) => rows.find((r) => r.code === code)?.name ?? code
  return (rule: PostingRule) => [
    rule.family && (setup.natures.includes(rule.family) ? t(`accounting.nature.names.${rule.family}`) : find(setup.families, rule.family)), rule.tax && find(setup.taxes, rule.tax), rule.method && t(`accounting.rule.methods.${rule.method}`), rule.establishment,
  ].filter(Boolean).join(' · ') || t('accounting.rule.anyCase')
}

function RuleRow({ rule, data }: { rule: PostingRule; data: Data }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const title = useConditions(data.setup)(rule)
  const name = { name: `${rule.kind_label}, ${title}` }
  const [latest] = rule.versions
  const draft = latest && isDraftRule(latest) ? latest : null
  const [panel, setPanel] = useState<'edit' | 'history' | null>(null)
  const [trial, setTrial] = useState<RuleTrial[] | null>(null)
  const act = useOrgMutation<unknown, string>((action) => ({ path: `accounting/posting-rules/${rule.id}/${action}`, here: true, body: {} }))
  const remove = useOrgMutation(() => ({ path: `accounting/posting-rules/${rule.id}`, method: 'DELETE', here: true, body: { version: draft?.version } }))
  const busy = act.isPending || remove.isPending
  const live = rule.versions.filter((v) => !isDraftRule(v))
  const single = data.setup.kinds.find((k) => k.code === rule.kind)!.single
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p><strong>{title}</strong></p>
          {draft && <VersionLine version={draft} single={single} />}
          {live[0] && <VersionLine version={live[0]} single={single} />}
          {panel === 'history' && live.slice(1).map((v) => <VersionLine key={v.number} version={v} single={single} />)}
        </div>
        <div className="flex flex-wrap gap-2">
          {live.length > 1 && <Button aria-expanded={panel === 'history'} onClick={() => setPanel(panel === 'history' ? null : 'history')}>{t('accounting.rule.history')}</Button>}
          {canHere('posting_rule.edit') && panel !== 'edit' && <Button aria-label={t('accounting.rule.editNamed', name)} onClick={() => { setTrial(null); setPanel('edit') }}>{t('accounting.edit')}</Button>}
          {draft && canHere('posting_rule.edit') && panel !== 'edit' && (
            <>
              <Button disabled={busy} aria-label={t('accounting.rule.testNamed', name)} onClick={() => act.mutate('test', { onSuccess: (result) => setTrial(result as RuleTrial[]) })}>{t('accounting.rule.test')}</Button>
              <Button disabled={busy} aria-label={t('accounting.rule.removeNamed', name)} onClick={() => { if (window.confirm(t('accounting.rule.removeConfirm'))) remove.mutate(undefined) }}>{t('accounting.rule.remove')}</Button>
            </>
          )}
          {draft?.status === 'testee' && !draft.mine && canHere('posting_rule.publish') && panel !== 'edit' && (
            <Button variant="primary" disabled={busy} aria-label={t('accounting.rule.publishNamed', name)} onClick={() => { if (window.confirm(showDates(t('accounting.rule.publishConfirm', { date: draft.valid_from })))) { setTrial(null); act.mutate('publish') } }}>{t('accounting.rule.publish')}</Button>
          )}
        </div>
      </div>
      {draft?.status === 'testee' && draft.mine && <p className="text-sm">{t('accounting.rule.needsOther')}</p>}
      <ErrorMessage error={act.error ?? remove.error} />
      {trial && <Trial rows={trial} onClose={() => setTrial(null)} />}
      {panel === 'edit' && <EditPanel rule={rule} draft={draft} data={data} onDone={() => setPanel(null)} />}
    </li>
  )
}

function VersionLine({ version, single }: { version: RuleVersion; single: boolean }) {
  const { t } = useTranslation()
  const dates = version.valid_to ? showDates(t('accounting.rule.fromTo', { start: version.valid_from, end: version.valid_to })) : showDates(t('accounting.rule.since', { start: version.valid_from }))
  return (
    <div className="text-sm">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={RULE_TONES[version.status]}>{t(`accounting.rule.statuses.${version.status}`)}</Badge>
        {version.incomplete && <Badge tone="critical">{t('accounting.rule.incomplete')}</Badge>}
        <span className="text-neutral-600">{[dates, version.published_by ? t('accounting.rule.publishedBy', { name: version.published_by }) : version.edited_by].filter(Boolean).join(' · ')}</span>
      </p>
      {version.lines.length === 0 && <p>{t('accounting.rule.noEffect')}</p>}
      <ul>
        {version.lines.map((l, i) => (
          <li key={i}>
            {t(single ? 'accounting.entry.account' : `accounting.${l.side}`)} : {l.source === 'moyen' ? t('accounting.rule.methodAccount') : l.account_id ? <><strong className="tabular-nums">{l.account_number}</strong> {l.account_label}</> : <em>{l.wanted ? t('accounting.rule.wanted', { number: l.wanted }) : t('accounting.rule.toChoose')}</em>}
            {[l.department, l.third_party].filter(Boolean).map((text) => ` · ${text}`)}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Dernières pièces de ce cas : ce que la règle change, avant de la publier (RG-IMA-05). */
function Trial({ rows, onClose }: { rows: RuleTrial[]; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-3 rounded border p-3 text-sm">
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{t('accounting.rule.trial')}</CardTitle>
      {rows.length === 0 && <p>{t('accounting.rule.noExample')}</p>}
      {rows.map((r) => (
        <div key={r.document_id} className="space-y-1">
          <p className="flex flex-wrap items-center gap-2"><strong>{r.label}</strong> {showDates(r.day)} {!r.changed && <Badge>{t('accounting.rule.unchanged')}</Badge>}</p>
          <div className="grid gap-3 lg:grid-cols-2">
            {r.changed && <Side title={t('accounting.rule.before')} side={r.before} />}
            <Side title={t('accounting.rule.after')} side={r.after} />
          </div>
        </div>
      ))}
    </div>
  )
}

function Side({ title, side }: { title: string; side: RuleTrial['before'] }) {
  return (
    <div className="overflow-x-auto">
      <p className="text-neutral-600">{title}</p>
      {side.message && <p>{side.message}</p>}
      <table className="w-full">
        <tbody>
          {side.lines.map((l, i) => (
            <tr key={i} className="border-t">
              <td className="py-1 pr-3"><strong className="tabular-nums">{l.account_number}</strong> {[l.account_label, l.third_party, l.department].filter(Boolean).join(' · ')}</td>
              <td className="whitespace-nowrap py-1 pr-3 text-right tabular-nums">{figure(l.debit, decimalsOf(l.debit))}</td>
              <td className="whitespace-nowrap py-1 text-right tabular-nums">{figure(l.credit, decimalsOf(l.credit))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

type LineDraft = { key: number; side: 'debit' | 'credit'; source: 'fixe' | 'moyen'; account: string; amount: 'montant' | 'contrepartie'; department: string; party: string | null }
let last = 0
const blank = (side: LineDraft['side']): LineDraft => ({ key: ++last, side, source: 'fixe', account: '', amount: 'montant', department: '', party: null })
const fromVersion = (version?: RuleVersion): LineDraft[] => (version?.lines ?? []).map((l) => ({
  key: ++last, side: l.side, source: l.source, account: l.account_id ? `${l.account_number} ${l.account_label}` : '', amount: l.amount, department: l.department_id ?? '', party: l.third_party_id,
}))
const known = (lines: LineDraft[], accounts: Account[]) => lines.every((l) => l.source === 'moyen' || !l.account.trim() || findAccount(l.account, accounts))
const toBody = (lines: LineDraft[], accounts: Account[]) => lines.map((l) => {
  const account = l.source === 'fixe' ? findAccount(l.account, accounts) : undefined
  return { side: l.side, source: l.source, amount: l.amount, account_id: account?.id ?? null, department_id: account && needsDepartment(account) ? l.department || null : null, third_party_id: l.party }
})

function EditPanel({ rule, draft, data, onDone }: { rule: PostingRule; draft: RuleVersion | null; data: Data; onDone: () => void }) {
  const { t } = useTranslation()
  const kind = data.setup.kinds.find((k) => k.code === rule.kind)!
  const [lines, setLines] = useState(() => fromVersion(draft ?? rule.versions[0]))
  const [from, setFrom] = useState(draft?.valid_from ?? '')
  const save = useOrgMutation<PostingRule>(() => ({ path: `accounting/posting-rules/${rule.id}`, method: 'PATCH', here: true, body: { version: draft?.version ?? 0, valid_from: from, lines: toBody(lines, data.accounts) } }), onDone)
  return (
    <form className="space-y-4 rounded border p-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      {!draft && <p className="text-sm">{t('accounting.rule.newVersion')}</p>}
      <Field type="date" label={t('accounting.rule.validFrom')} value={from} min={data.setup.start ?? undefined} onChange={(e) => setFrom(e.target.value)} required />
      <LinesEditor kind={kind} lines={lines} data={data} onChange={setLines} />
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending || !known(lines, data.accounts)}>{t('accounting.rule.save')}</Button>
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

function CreatePanel({ data, onDone }: { data: Data; onDone: () => void }) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [code, setCode] = useState(data.setup.kinds[0].code)
  const kind = data.setup.kinds.find((k) => k.code === code)!
  const [only, setOnly] = useState<Record<string, string>>({})
  const [here, setHere] = useState(false)
  const start = (single: boolean) => (single ? [blank('debit')] : [blank('debit'), blank('credit')])
  const [lines, setLines] = useState(() => start(kind.single))
  const save = useOrgMutation<PostingRule>(() => ({
    path: 'accounting/posting-rules', here: true,
    body: { kind: code, establishment_id: here ? establishmentId : null, ...Object.fromEntries(kind.conditions.map((c) => [c, only[c] ?? ''])), lines: toBody(lines, data.accounts) },
  }), onDone)
  const choices: Record<string, { code: string; name: string }[]> = {
    family: kind.natures ? data.setup.natures.map((n) => ({ code: n, name: t(`accounting.nature.names.${n}`) })) : data.setup.families, tax: data.setup.taxes, method: data.setup.methods.map((m) => ({ code: m, name: t(`accounting.rule.methods.${m}`) })),
  }
  return (
    <section>
      <CardTitle>{t('accounting.rule.new')}</CardTitle>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Select label={t('accounting.rule.kind')} value={code} onChange={(e) => { setCode(e.target.value); setOnly({}); setLines(start(data.setup.kinds.find((k) => k.code === e.target.value)!.single)) }}>
            {data.setup.kinds.map((k) => <option key={k.code} value={k.code}>{k.label}</option>)}
          </Select>
          {kind.conditions.map((c) => (
            <Select key={c} label={t(c === 'family' && kind.natures ? 'accounting.nature.condition' : `accounting.rule.conditions.${c}`)} value={only[c] ?? ''} onChange={(e) => setOnly({ ...only, [c]: e.target.value })}>
              <option value="">{t('accounting.rule.any')}</option>
              {choices[c].map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
            </Select>
          ))}
        </div>
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={here} onChange={(e) => setHere(e.target.checked)} /> {t('accounting.rule.onlyHere')}</label>
        <LinesEditor kind={kind} lines={lines} data={data} onChange={setLines} />
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" disabled={save.isPending || !known(lines, data.accounts)}>{t('accounting.rule.create')}</Button>
          <Button onClick={onDone}>{t('common.cancel')}</Button>
        </div>
      </form>
    </section>
  )
}

function LinesEditor({ kind, lines, data, onChange }: { kind: RuleSetup['kinds'][number]; lines: LineDraft[]; data: Data; onChange: (lines: LineDraft[]) => void }) {
  const { t } = useTranslation()
  const listId = useId()
  const usable = data.accounts.filter(postable)
  const set = (key: number, values: Partial<LineDraft>) => onChange(lines.map((l) => (l.key === key ? { ...l, ...values } : l)))
  return (
    <div className="space-y-4">
      <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={`${a.number} ${a.label}`} />)}</datalist>
      {lines.length === 0 && <p className="text-sm">{t('accounting.rule.noEffect')}</p>}
      {lines.map((l, i) => {
        const account = l.source === 'fixe' ? findAccount(l.account, data.accounts) : undefined
        const number = { number: i + 1 }
        return (
          <fieldset key={l.key} className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <legend className="text-sm font-semibold">{t('accounting.entry.line', number)}</legend>
            {!kind.single && (
              <Select label={t('accounting.rule.side')} value={l.side} onChange={(e) => set(l.key, { side: e.target.value as LineDraft['side'] })}>
                {(['debit', 'credit'] as const).map((s) => <option key={s} value={s}>{t(`accounting.${s}`)}</option>)}
              </Select>
            )}
            {kind.uses_method && (
              <Select label={t('accounting.rule.source')} value={l.source} onChange={(e) => set(l.key, { source: e.target.value as LineDraft['source'] })}>
                {(['fixe', 'moyen'] as const).map((s) => <option key={s} value={s}>{t(`accounting.rule.sources.${s}`)}</option>)}
              </Select>
            )}
            {l.source === 'fixe' && (
              <div className="sm:col-span-2">
                <Field label={t('accounting.entry.account')} list={listId} autoComplete="off" placeholder={t('accounting.entry.accountHint')} value={l.account} onChange={(e) => set(l.key, { account: e.target.value })} />
                {l.account.trim() && !account && <p className="mt-1 text-xs text-red-700">{t('accounting.entry.unknownAccount')}</p>}
              </div>
            )}
            {account && needsDepartment(account) && (
              <Select label={t('accounting.entry.department')} value={l.department} onChange={(e) => set(l.key, { department: e.target.value })} required>
                <option value="" disabled>{t('accounting.choose')}</option>
                {data.departments.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
              </Select>
            )}
            {kind.uses_counter && (
              <Select label={t('accounting.rule.amount')} value={l.amount} onChange={(e) => set(l.key, { amount: e.target.value as LineDraft['amount'] })}>
                {(['montant', 'contrepartie'] as const).map((a) => <option key={a} value={a}>{t(`accounting.rule.amounts.${a}`)}</option>)}
              </Select>
            )}
            {!kind.single && <Button aria-label={t('accounting.entry.removeLine', number)} onClick={() => onChange(lines.filter((x) => x.key !== l.key))}>{t('accounting.entry.remove')}</Button>}
          </fieldset>
        )
      })}
      {!kind.single && <Button onClick={() => onChange([...lines, blank(lines.length ? 'credit' : 'debit')])}>{t('accounting.entry.addLine')}</Button>}
    </div>
  )
}

import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { AssetFamilies } from './AssetFamilies'
import { ASSET_STATUSES, ASSET_TONES, ENTRY_TONES, monthName, useYears, type AssetControl, type AssetCount, type AssetCountRow, type AssetFamily, type AssetImportRow, type AssetPage, type DepreciationMonth, type Situation } from './model'
import { LedgerFrame } from './shared'

const VIEWS = ['fiches', 'depenses', 'dotations', 'inventaire', 'familles', 'reprise'] as const
type View = (typeof VIEWS)[number]

/** E166 : registre des immobilisations, dotations et inventaire physique (Comptabilité, 12.1). */
export function AssetsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const views = VIEWS.filter((v) => canHere('fixed_asset.edit') || v !== 'reprise')
  const view: View = views.find((v) => v === params.get('view')) ?? 'fiches'
  return (
    <LedgerFrame title={t('menu.accounting.assets')} help={t('accounting.asset.help')} actions={canHere('fixed_asset.edit') && <LinkButton to="/immobilisations/nouvelle" variant="primary">{t('accounting.asset.new')}</LinkButton>}>
      {(situation) => {
        if (situation.ledger!.status !== 'actif') return <p>{t('accounting.entry.inactive')}</p>
        return (
          <>
            <div className="flex flex-wrap gap-2">
              {views.map((v) => <button key={v} type="button" aria-pressed={view === v} className="tab min-h-11" onClick={() => setParams({ view: v }, { replace: true })}>{t(`accounting.asset.views.${v}`)}</button>)}
            </div>
            {view === 'fiches' && <Register situation={situation} />}
            {view === 'depenses' && <Waiting />}
            {view === 'dotations' && <Runs today={situation.today} />}
            {view === 'inventaire' && <Counts situation={situation} />}
            {view === 'familles' && <AssetFamilies />}
            {view === 'reprise' && <Import />}
          </>
        )
      }}
    </LedgerFrame>
  )
}

function Register({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const families = useHereQuery<AssetFamily[]>('accounting/fixed-asset-families')
  const page = Number(params.get('page') ?? 1)
  const query = new URLSearchParams({ page: String(page) })
  for (const name of ['search', 'status', 'family', 'establishment']) if (params.get(name)) query.set(name, params.get(name)!)
  const found = useHereQuery<AssetPage>(`accounting/fixed-assets?${query}`)
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  const labels = new URLSearchParams(query)
  labels.delete('page')
  return (
    <section className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field type="search" label={t('accounting.asset.search')} value={params.get('search') ?? ''} onChange={(e) => change('search', e.target.value)} />
        <Select label={t('accounting.asset.status')} value={params.get('status') ?? ''} onChange={(e) => change('status', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {ASSET_STATUSES.map((s) => <option key={s} value={s}>{t(`accounting.asset.statuses.${s}`)}</option>)}
        </Select>
        <Select label={t('accounting.asset.family')} value={params.get('family') ?? ''} onChange={(e) => change('family', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {families.data?.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
        </Select>
        {situation.places.length > 1 && (
          <Select label={t('accounting.entry.place')} value={params.get('establishment') ?? ''} onChange={(e) => change('establishment', e.target.value)}>
            <option value="">{t('common.all')}</option>
            {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        )}
      </div>
      <ErrorMessage error={found.error ?? families.error} />
      {found.isPending && <Loading />}
      {found.data?.count === 0 && <p>{t('accounting.asset.none')}</p>}
      {found.data && found.data.count > 0 && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <span>{t('accounting.asset.count', { count: found.data.count })}</span>
            <Link className="underline" to={`/immobilisations/etiquettes?${labels}`}>{t('accounting.asset.labels')}</Link>
          </div>
          <ul className="divide-y">
            {found.data.results.map((a) => (
              <li key={a.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2">
                    <Link className="font-semibold underline" to={`/immobilisations/${a.id}`}>{a.label}</Link>
                    <span className="text-sm tabular-nums text-neutral-600">{a.code}</span>
                    {a.status !== 'en_service' && <Badge tone={ASSET_TONES[a.status]}>{t(`accounting.asset.statuses.${a.status}`)}</Badge>}
                  </p>
                  <p className="text-sm text-neutral-600">{[a.family, a.establishment, a.department, a.location].filter(Boolean).join(' · ')}</p>
                </div>
                <div className="text-right text-sm">
                  <p className="font-semibold tabular-nums">{amount(a.net, situation.currency)}</p>
                  <p className="tabular-nums text-neutral-600">{t('accounting.asset.ofCost', { cost: amount(a.cost, situation.currency) })}</p>
                </div>
              </li>
            ))}
          </ul>
          {(page > 1 || found.data.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => change('page', String(page - 1))}>{t('common.previous')}</Button>
              <Button disabled={!found.data.next} onClick={() => change('page', String(page + 1))}>{t('common.next')}</Button>
            </div>
          )}
        </>
      )}
    </section>
  )
}

/** Ce que les comptes portent et qu'aucune fiche ne reprend, puis l'écart entre les deux (RG-IMM-03). */
function Waiting() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<AssetControl | undefined>('accounting/fixed-assets/control')
  if (found.isPending) return <Loading />
  if (found.error) return <ErrorMessage error={found.error} />
  const data = found.data
  if (!data) return <p>{t('accounting.period.none')}</p>
  return (
    <>
      <section>
        <CardTitle>{t('accounting.asset.views.depenses')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('accounting.asset.waitingHelp')}</p>
        {data.candidates.length === 0 && <p>{t('accounting.asset.noWaiting')}</p>}
        <ul className="divide-y">
          {data.candidates.map((c) => (
            <li key={c.line_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <p><strong>{c.label}</strong> <span className="tabular-nums">{amount(c.amount, data.currency)}</span></p>
                <p className="text-sm text-neutral-600">{showDates(c.day)} · {c.account} · {c.establishment} · <Link className="underline" to={`/ecritures/${c.entry_id}`}>{c.entry}</Link></p>
              </div>
              {canHere('fixed_asset.edit') && <LinkButton to={`/immobilisations/nouvelle?line=${c.line_id}`} aria-label={t('accounting.asset.createNamed', { name: c.label })}>{t('accounting.asset.create')}</LinkButton>}
            </li>
          ))}
        </ul>
      </section>
      {data.gaps && (
        <section>
          <CardTitle>{t('accounting.asset.control')}</CardTitle>
          {data.gaps.length === 0
            ? <p><Badge tone="good">{t('accounting.asset.agrees')}</Badge></p>
            : (
              <>
                <p className="text-sm">{t('accounting.asset.gapHelp')}</p>
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead><tr>{(['account', 'books', 'cards', 'gap'] as const).map((c, i) => <th key={c} className={`px-2 py-2 ${i ? 'text-right' : 'text-left'}`}>{t(`accounting.asset.gaps.${c}`)}</th>)}</tr></thead>
                    <tbody>
                      {data.gaps.map((g) => (
                        <tr key={g.number} className="border-t">
                          <td className="px-2 py-2 tabular-nums">{g.number}</td>
                          {[g.books, g.cards, g.gap].map((v, i) => <td key={i} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{amount(v, data.currency)}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
        </section>
      )}
    </>
  )
}

function Runs({ today }: { today: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const years = useYears()
  const [chosen, setChosen] = useState('')
  const months = (years.data ?? []).flatMap((y) => y.periods).filter((p) => p.kind === 'mois' && p.starts_on <= today).sort((a, b) => b.starts_on.localeCompare(a.starts_on))
  const id = chosen || months[0]?.id
  const found = useHereQuery<DepreciationMonth>(`accounting/depreciation-runs?period=${id}`, !!id)
  const run = useOrgMutation<DepreciationMonth, void>(() => ({ path: 'accounting/depreciation-runs', here: true, body: { period_id: id } }))
  const cancel = useOrgMutation<void, string>((entry) => ({ path: `accounting/depreciation-runs/${entry}/cancel`, here: true }))
  const data = found.data
  const may = canHere('fixed_asset.edit')
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.asset.views.dotations')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.asset.runHelp')}</p>
      {years.isPending && <Loading />}
      <ErrorMessage error={years.error ?? found.error} />
      {id && (
        <div className="max-w-xs">
          <Select label={t('accounting.asset.month')} value={id} onChange={(e) => { setChosen(e.target.value); run.reset(); cancel.reset() }}>
            {months.map((m) => <option key={m.id} value={m.id}>{monthName(m.starts_on)} ({t(`accounting.period.statuses.${m.status}`)})</option>)}
          </Select>
        </div>
      )}
      {data?.entries.map((e) => (
        <div key={e.id} className="flex flex-wrap items-center gap-3 text-sm">
          <Link className="font-semibold underline" to={`/ecritures/${e.id}`}>{e.name}</Link>
          <Badge tone={ENTRY_TONES[e.status]}>{t(`accounting.entry.statuses.${e.status}`)}</Badge>
          <span>{t('accounting.asset.runDone', { count: e.assets, total: amount(e.total, data.currency) })}</span>
          {may && (e.status === 'brouillard' || e.status === 'a_approuver') && <Button disabled={cancel.isPending} onClick={() => { if (window.confirm(t('accounting.asset.runCancelConfirm'))) cancel.mutate(e.id) }}>{t('accounting.asset.runCancel')}</Button>}
        </div>
      ))}
      {data && data.waiting.length === 0 && data.entries.length === 0 && <p>{t(data.status === 'ouverte' ? 'accounting.asset.runNothing' : 'accounting.asset.runClosed')}</p>}
      {data && data.waiting.length > 0 && (
        <>
          <ul className="divide-y text-sm">
            {data.waiting.map((w, i) => (
              <li key={i} className="flex flex-wrap justify-between gap-3 py-2">
                <span><Link className="underline" to={`/immobilisations/${w.asset_id}`}>{w.code}</Link> {w.label}{w.component !== w.label && ` · ${w.component}`}</span>
                <span className="tabular-nums">{amount(w.amount, data.currency)}</span>
              </li>
            ))}
            <li className="flex justify-between gap-3 py-2 font-semibold"><span>{t('accounting.total', { currency: data.currency })}</span><span className="tabular-nums">{amount(data.waiting_total, data.currency)}</span></li>
          </ul>
          {may && <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate()}>{t(data.entries.length ? 'accounting.asset.runMore' : 'accounting.asset.run')}</Button>}
        </>
      )}
      <ErrorMessage error={run.error ?? cancel.error} />
    </section>
  )
}

function Counts({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const found = useHereQuery<AssetCountRow[]>('accounting/asset-counts')
  const [place, setPlace] = useState(establishmentId ?? '')
  const start = useOrgMutation<AssetCount, void>(() => ({ path: 'accounting/asset-counts', here: true, body: { establishment_id: place } }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.asset.views.inventaire')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.asset.countHelp')}</p>
      {canHere('fixed_asset.edit') && (
        <div className="flex flex-wrap items-end gap-3">
          {situation.places.length > 1 && (
            <Select label={t('accounting.entry.place')} value={place} onChange={(e) => setPlace(e.target.value)}>
              {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
          )}
          <Button variant="primary" disabled={start.isPending} onClick={() => start.mutate()}>{t('accounting.asset.startCount')}</Button>
        </div>
      )}
      <ErrorMessage error={start.error ?? found.error} />
      {found.isPending && <Loading />}
      {found.data?.length === 0 && <p>{t('accounting.asset.noCount')}</p>}
      <ul className="divide-y">
        {found.data?.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <span className="flex flex-wrap items-center gap-2">
              <Link className="font-semibold underline" to={`/immobilisations/inventaire/${c.id}`}>{showDates(t('accounting.asset.countOf', { place: c.establishment, day: c.started_on }))}</Link>
              <Badge tone={c.closed_at ? 'good' : 'info'}>{t(c.closed_at ? 'accounting.asset.countClosed' : 'accounting.asset.countOpen')}</Badge>
            </span>
            <span className="text-sm">{t('accounting.asset.seen', { count: c.seen })}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Reprise d'un autre système : le fichier est lu d'abord, écrit après accord, en entier ou pas du tout. */
function Import() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [rows, setRows] = useState<AssetImportRow[] | null>(null)
  const [state, setState] = useState<{ busy: boolean; done: boolean; error: unknown }>({ busy: false, done: false, error: null })
  const wrong = rows?.filter((r) => r.message) ?? []
  async function send(chosen: File, confirm: boolean) {
    setState({ busy: true, done: false, error: null })
    const form = new FormData()
    form.append('file', chosen)
    form.append('confirm', String(confirm))
    try {
      setRows(await upload<AssetImportRow[]>('accounting/fixed-assets/import', { organisationId, establishmentId }, form))
      setState({ busy: false, done: confirm, error: null })
      if (confirm) await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (error) {
      if (!confirm) setRows(null)
      setState({ busy: false, done: false, error })
    }
  }
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.asset.views.reprise')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.asset.importHelp')}</p>
      <p className="text-sm text-neutral-600">{t('accounting.asset.importColumns')}</p>
      <Field type="file" accept=".csv,text/csv" label={t('accounting.asset.importFile')} disabled={state.busy} onChange={(e) => {
        const chosen = e.target.files?.[0] ?? null
        setFile(chosen)
        setRows(null)
        setState({ busy: false, done: false, error: null })
        if (chosen) void send(chosen, false)
      }} />
      <ErrorMessage error={state.error} />
      {rows && (
        <p role="status">{state.done ? <strong>{t('accounting.asset.imported', { count: rows.length })}</strong> : wrong.length ? t('accounting.asset.importWrong', { count: wrong.length, total: rows.length }) : t('accounting.asset.importReady', { count: rows.length })}</p>
      )}
      {wrong.length > 0 && <ul className="max-h-80 divide-y overflow-auto text-sm">{wrong.map((r) => <li key={r.line} className="py-2">{t('accounting.asset.importLine', { line: r.line, name: r.label || r.code })} {r.message}</li>)}</ul>}
      {rows && file && !state.done && wrong.length === 0 && <Button variant="primary" disabled={state.busy} onClick={() => void send(file, true)}>{t('accounting.asset.importConfirm', { count: rows.length })}</Button>}
    </section>
  )
}

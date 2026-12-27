import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, openPdf } from '@/features/socle/billing'
import { BATCH_TONES, count, decimal, figure, localTime, moment, only, pieces, useBoard, usePlaces, type LinenBatch, type LinenBatchRow, type LinenPlace, type Page } from './model'
import { Products } from './Products'
import { LinenPage, Pager, ReasonAction } from './shared'

type Line = LinenBatch['lines'][number]


function Marks({ row }: { row: LinenBatchRow }) {
  const { t } = useTranslation()

  return (
    <>
      <Badge tone={BATCH_TONES[row.status]}>{t(`laundry.batches.statuses.${row.status}`)}</Badge>
      {row.late && <Badge tone="critical">{t('laundry.batches.late')}</Badge>}
      {row.to_claim > 0 && <Badge tone="critical">{t('laundry.batches.claim', { count: row.to_claim })}</Badge>}
    </>
  )
}

/** Lots de lavage : ce qui se prépare, ce qui est parti, ce qui reste à régler (E192). */
export function LinenBatchesPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [page, setPage] = useState(1)
  const [all, setAll] = useState(false)
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Page<LinenBatchRow>>(`laundry/batches?page=${page}${all ? '' : '&ongoing=true'}`)
  return (
    <LinenPage title={t('menu.laundry.batches')} subtitle={t('laundry.batches.help')} loading={list.isPending} error={list.error}
      actions={canHere('laundry_batch.manage') && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('laundry.batches.new')}</Button>}>
      {adding && <DraftForm onDone={(batch) => navigate(`/linge/lots/${batch.id}`)} onCancel={() => setAdding(false)} />}
      <label className="flex gap-2"><input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); setPage(1) }} /> {t('laundry.batches.showAll')}</label>
      {list.data?.results.length === 0 && <p>{t(all ? 'laundry.batches.none' : 'laundry.batches.noneOngoing')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-1 py-2">
            <p className="flex flex-wrap items-center gap-2"><Link className="font-semibold underline" to={`/linge/lots/${row.id}`}>{row.number}</Link> <span>{row.carrier}</span> <Marks row={row} /></p>
            <p className="text-sm text-neutral-600">
              {[t('laundry.batches.pieces', { count: row.pieces }), row.sent_at && t('laundry.batches.sentOn', { date: moment(row.sent_at) }), row.status === 'envoye' && t('laundry.batches.dueOn', { date: moment(row.due_at!) })].filter(Boolean).join(' · ')}
            </p>
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </LinenPage>
  )
}

export function PlacePick({ label, places, value, onChange }: { label: string; places: LinenPlace[]; value: string; onChange: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={label} required value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('laundry.choose')}</option>
      {places.map((p) => <option key={p.id} value={p.id}>{p.provider_name && p.provider_name !== p.name ? `${p.name} (${p.provider_name})` : p.name}</option>)}
    </Select>
  )
}

/** Préparer un lot, ou corriger celui qui n'est pas parti. */
function DraftForm({ row, onDone, onCancel }: { row?: LinenBatch; onDone: (batch: LinenBatch) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const board = useBoard()
  const places = usePlaces()
  const [values, setValues] = useState({ from: row?.from_place_id ?? null, to: row?.to_place_id ?? null, due: row?.due_at ? localTime(row.due_at) : '', weight: row?.weight ?? '', note: row?.note ?? '' })
  const [typed, setTyped] = useState<Record<string, string>>(Object.fromEntries(row?.lines.map((l) => [l.linen_type_id, String(l.sent)]) ?? []))
  const set = (part: Partial<typeof values>) => setValues({ ...values, ...part })
  const dirty = places.data?.filter((p) => p.state === 'sale') ?? []
  const washing = places.data?.filter((p) => p.state === 'en_lavage') ?? []
  // Un seul lieu possible : il est déjà choisi.
  const from = values.from ?? only(dirty)
  const to = values.to ?? only(washing)
  const present = new Map(board.data?.places.find((p) => p.id === from)?.lines.map((l) => [l.linen_type_id, l.quantity]))
  const shown = board.data?.types.filter((x) => present.has(x.id) || row?.lines.some((l) => l.linen_type_id === x.id)) ?? []
  const lines = shown.flatMap((x) => { const quantity = pieces(typed[x.id] ?? ''); return quantity ? [{ linen_type_id: x.id, quantity }] : [] })
  const total = lines.reduce((n, l) => n + l.quantity, 0)
  const byKilo = washing.find((p) => p.id === to)?.price_basis === 'kilo'
  const save = useOrgMutation<LinenBatch>(() => ({
    path: `laundry/batches${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { ...(row && { version: row.version }), from_place_id: from, to_place_id: to, due_at: values.due ? new Date(values.due).toISOString() : null, weight: decimal(values.weight), note: values.note, lines },
  }), onDone)
  const title = t(row ? 'laundry.batches.edit' : 'laundry.batches.new')
  return (
    <form aria-label={title} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{title}</CardTitle>
      <ErrorMessage error={board.error ?? places.error} />
      {places.data && (dirty.length === 0 || washing.length === 0) && <p>{t('laundry.batches.noDirtyPlace')}</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        <PlacePick label={t('laundry.batches.from')} places={dirty} value={from} onChange={(id) => { set({ from: id }); setTyped({}) }} />
        <PlacePick label={t('laundry.batches.to')} places={washing} value={to} onChange={(id) => set({ to: id })} />
      </div>
      {from && board.data && shown.length === 0 && <p>{t('laundry.batches.noDirty')}</p>}
      <ul className="divide-y">
        {shown.map((x) => (
          <li key={x.id} className="flex flex-wrap items-end gap-3 py-2">
            <div className="min-w-40 flex-1 self-center"><p className="font-semibold">{x.name}</p><p className="text-sm text-neutral-600">{t('laundry.present', { count: present.get(x.id) ?? 0 })}</p></div>
            <Field label={t('laundry.quantity')} aria-label={t('laundry.quantityOf', { name: x.name })} className="w-28" inputMode="numeric" pattern="[0-9]*" value={typed[x.id] ?? ''} onChange={(e) => setTyped({ ...typed, [x.id]: e.target.value })} />
            <Button className="min-h-11" aria-label={t('laundry.allOf', { name: x.name })} onClick={() => setTyped({ ...typed, [x.id]: String(present.get(x.id) ?? 0) })}>{t('laundry.all')}</Button>
          </li>
        ))}
      </ul>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field type="datetime-local" label={t('laundry.batches.due_label')} value={values.due} onChange={(e) => set({ due: e.target.value })} />
        <Field label={t('laundry.batches.weight')} inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" value={values.weight} onChange={(e) => set({ weight: e.target.value })} />
      </div>
      {byKilo && !values.weight.trim() && <p className="text-sm text-neutral-600">{t('laundry.batches.weightHelp')}</p>}
      <Field label={t('laundry.note')} maxLength={200} value={values.note} onChange={(e) => set({ note: e.target.value })} />
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!total || !from || !to || save.isPending}>
        {row ? t('profile.save') : total ? t('laundry.batches.prepareCount', { count: total }) : t('laundry.batches.prepare')}
      </Button>
    </form>
  )
}

/** Un lot : départ, retour, manquants, clôture. */
export function LinenBatchPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const [failure, setFailure] = useState<Error | null>(null)
  const query = useHereQuery<LinenBatch>(`laundry/batches/${id}`)
  const batch = query.data
  const manage = canHere('laundry_batch.manage')
  return (
    <LinenPage back="/linge/lots" title={batch ? `${batch.number} · ${batch.carrier}` : t('menu.laundry.batches')} loading={query.isPending} error={query.error}
      actions={batch && batch.status !== 'annule' && <Button onClick={() => { setFailure(null); openPdf(`laundry/batches/${batch.id}/slip`, { organisationId, establishmentId }).catch(setFailure) }}>{t('laundry.batches.slip')}</Button>}>
      <ErrorMessage error={failure} />
      {batch && (
        <>
          <Facts batch={batch} />
          {batch.status === 'a_envoyer' && manage && <Departure key={batch.version} batch={batch} />}
          {batch.status !== 'a_envoyer' && <Content batch={batch} />}
          {batch.status === 'envoye' && manage && <Receive batch={batch} />}
          {batch.lines.some((l) => l.missing) && <Claims batch={batch} editable={manage && batch.status === 'recu'} />}
          {batch.status === 'recu' && manage && <Closing batch={batch} />}
        </>
      )}
    </LinenPage>
  )
}

function Facts({ batch }: { batch: LinenBatch }) {
  const { t } = useTranslation()
  const by = (key: 'prepared' | 'sentBy' | 'receivedBy' | 'closedBy', at: string | null, name: string | null) => at && t(`laundry.batches.${key}`, { date: moment(at), name: name ?? '—' })
  const steps = [by('prepared', batch.created_at, batch.created_by), by('sentBy', batch.sent_at, batch.sent_by), batch.due_at && !batch.received_at && t('laundry.batches.due', { date: moment(batch.due_at) }), by('receivedBy', batch.received_at, batch.received_by), by('closedBy', batch.closed_at, batch.closed_by)].filter(Boolean)
  const facts = [
    batch.weight && t('laundry.batches.weightOf', { weight: Number(batch.weight).toLocaleString('fr-FR') }),
    batch.outside && (batch.expected_cost ? t('laundry.batches.expected', { cost: amount(batch.expected_cost, batch.currency) }) : t('laundry.batches.expectedUnknown')),
    batch.loss_cost === null ? t('laundry.batches.lossUnknown') : Number(batch.loss_cost) > 0 && t('laundry.batches.lossCost', { cost: amount(batch.loss_cost, batch.currency) }),
    batch.program && t('laundry.products.program', { name: batch.program }) + (batch.cycles ? ` (${t('laundry.products.cyclesOf', { count: batch.cycles })})` : ''),
    batch.invoice && t('laundry.batches.invoice', { name: batch.invoice }),
  ].filter(Boolean)
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap gap-2"><Marks row={batch} /></p>
      <ul className="text-sm text-neutral-600">{steps.map((s) => <li key={String(s)}>{s}</li>)}</ul>
      {facts.length > 0 && <p>{facts.join(' · ')}</p>}
      {batch.products.length > 0 && (
        <ul className="text-sm" aria-label={t('laundry.products.title')}>
          {batch.products.map((p) => (
            <li key={p.name}>{[t('laundry.products.usedOf', { name: p.name, used: figure(p.used), unit: t(`laundry.units_.${p.unit}`) }), p.used !== p.planned && t('laundry.products.plannedOf', { planned: figure(p.planned) }), p.warehouse, p.cost && amount(p.cost, batch.currency)].filter(Boolean).join(' · ')}</li>
          ))}
        </ul>
      )}
      {batch.note && <p>{batch.note}</p>}
      {batch.reason && <p>{t('laundry.batches.cancelledFor', { reason: batch.reason })}</p>}
    </div>
  )
}

function Departure({ batch }: { batch: LinenBatch }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const send = useOrgMutation(() => ({ path: `laundry/batches/${batch.id}/send`, here: true, body: { version: batch.version } }))
  if (editing) return <DraftForm row={batch} onDone={() => setEditing(false)} onCancel={() => setEditing(false)} />
  return (
    <>
      <Content batch={batch} />
      <div className="space-y-3">
        <p>{t(batch.due_at ? 'laundry.batches.sendHelp' : 'laundry.batches.needsDue')}</p>
        <ErrorMessage error={send.error} />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" className="min-h-11" disabled={!batch.due_at || send.isPending} onClick={() => send.mutate(undefined)}>{t('laundry.batches.send')}</Button>
          <Button className="min-h-11" onClick={() => setEditing(true)}>{t('laundry.batches.edit')}</Button>
          <ReasonAction path={`laundry/batches/${batch.id}/cancel`} label={t('laundry.batches.cancel')} confirm={t('laundry.batches.confirmCancel')} help={t('laundry.batches.cancelHelp')} />
        </div>
      </div>
    </>
  )
}

const RESULTS = ['clean', 'rewash', 'damaged', 'missing'] as const
const RESULT_TONES = { clean: 'good', rewash: 'info', damaged: 'warning', missing: 'critical' } as const

function Content({ batch }: { batch: LinenBatch }) {
  const { t } = useTranslation()
  return (
    <section>
      <CardTitle>{t('laundry.batches.content')}</CardTitle>
      <ul className="divide-y">
        {batch.lines.map((l) => (
          <li key={l.id} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2">
            <strong>{l.linen}</strong>
            <span className="tabular-nums">{t('laundry.batches.sentOf', { count: l.sent })}</span>
            {l.clean !== null && (
              <ul className="flex w-full flex-wrap gap-2 tabular-nums">
                {RESULTS.filter((r) => l[r]).map((r) => <li key={r}><Badge tone={RESULT_TONES[r]}>{t('laundry.batches.result', { what: t(`laundry.batches.${r}`), quantity: count(l[r]!) })}</Badge></li>)}
                {l.extra > 0 && <li><Badge tone="warning">{t('laundry.batches.extra', { count: l.extra })}</Badge></li>}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

const KINDS = ['clean', 'rewash', 'damaged'] as const
type Typed = Partial<Record<(typeof KINDS)[number], string>>

/** Ce qui manque ou dépasse se calcule ; l'excédent n'entre pas dans le propre rangé. */
function returned(line: Line, typed: Typed = {}) {
  const [clean, rewash, damaged] = KINDS.map((k) => (typed[k]?.trim() ? pieces(typed[k]) : k === 'clean' ? null : 0))
  if (clean === null || rewash === null || damaged === null) return null
  const gap = line.sent - clean - rewash - damaged
  const extra = Math.max(-gap, 0)
  if (extra > clean) return null
  return { line_id: line.id, clean: clean - extra, rewash, damaged, missing: Math.max(gap, 0), extra }
}

function Receive({ batch }: { batch: LinenBatch }) {
  const { t } = useTranslation()
  const places = usePlaces()
  const [typed, setTyped] = useState<Record<string, Typed>>({})
  const [chosen, setChosen] = useState<Typed>({})
  const [scrap, setScrap] = useState(true)
  const rows = batch.lines.map((line) => returned(line, typed[line.id]))
  const ready = rows.every((row) => row !== null)
  const change = (id: string, part: Typed) => setTyped({ ...typed, [id]: { ...typed[id], ...part } })
  const targets = KINDS.map((kind) => {
    const list = places.data?.filter((p) => p.state === { clean: 'propre', rewash: 'sale', damaged: 'en_reparation' }[kind]) ?? []
    const usual = kind === 'rewash' && list.some((p) => p.id === batch.from_place_id) ? batch.from_place_id : only(list)
    return { kind, list, needed: rows.some((row) => row && row[kind] > 0), value: chosen[kind] ?? usual }
  })
  const save = useOrgMutation(() => ({
    path: `laundry/batches/${batch.id}/receive`, here: true,
    body: { version: batch.version, lines: rows, scrap_damaged: scrap, ...Object.fromEntries(targets.map((x) => [`${x.kind}_place_id`, x.needed ? x.value : null])) },
  }))
  return (
    <form aria-label={t('laundry.batches.receive')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle>{t('laundry.batches.receive')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('laundry.batches.receiveHelp')}</p>
      <ul className="divide-y">
        {batch.lines.map((line, i) => (
          <li key={line.id} className="space-y-2 py-3">
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-40 flex-1 self-center"><p className="font-semibold">{line.linen}</p><p className="text-sm text-neutral-600">{t('laundry.batches.sentOf', { count: line.sent })}</p></div>
              <Button className="min-h-11" aria-label={t('laundry.batches.allCleanOf', { name: line.linen })} onClick={() => setTyped({ ...typed, [line.id]: { clean: String(line.sent) } })}>{t('laundry.batches.allClean')}</Button>
            </div>
            <div className="grid grid-cols-3 gap-3 sm:max-w-md">
              {KINDS.map((kind) => (
                <Field key={kind} label={t(`laundry.batches.${kind}`)} aria-label={t('laundry.batches.countOf', { what: t(`laundry.batches.${kind}`), name: line.linen })} className="w-full" required={kind === 'clean'} inputMode="numeric" pattern="[0-9]*" value={typed[line.id]?.[kind] ?? ''} onChange={(e) => change(line.id, { [kind]: e.target.value })} />
              ))}
            </div>
            <Balance row={rows[i]} />
          </li>
        ))}
      </ul>
      <div className="grid gap-4 sm:grid-cols-2">
        {targets.filter((x) => x.needed).map((x) => <PlacePick key={x.kind} label={t(`laundry.batches.${x.kind}Place`)} places={x.list} value={x.value} onChange={(id) => setChosen({ ...chosen, [x.kind]: id })} />)}
      </div>
      {targets[2].needed && <label className="flex gap-2"><input type="checkbox" checked={scrap} onChange={(e) => setScrap(e.target.checked)} /> {t('laundry.batches.scrap')}</label>}
      <p className="text-sm text-neutral-600">{t('laundry.batches.receiveFinal')}</p>
      <ErrorMessage error={places.error ?? save.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!ready || targets.some((x) => x.needed && !x.value) || save.isPending}>{t('laundry.batches.confirmReceive')}</Button>
    </form>
  )
}

function Balance({ row }: { row: ReturnType<typeof returned> }) {
  const { t } = useTranslation()
  if (!row) return null
  if (row.missing) return <p className="text-sm font-semibold text-red-800">{t('laundry.batches.missingOf', { count: row.missing })}</p>
  if (row.extra) return <p className="text-sm font-semibold text-amber-800">{t('laundry.batches.extraOf', { count: row.extra })}</p>
  return <p className="text-sm text-emerald-800">{t('laundry.batches.allBack')}</p>
}

function Claims({ batch, editable }: { batch: LinenBatch; editable: boolean }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-2">
      <CardTitle>{t('laundry.batches.claimTitle')}</CardTitle>
      {batch.to_claim > 0 && <p className="text-sm text-neutral-600">{t('laundry.batches.claimHelp')}</p>}
      <ul className="divide-y">
        {batch.lines.filter((l) => l.missing).map((l) => (
          <li key={l.id} className="space-y-2 py-2">
            <p><strong>{l.linen}</strong> : {[l.to_claim && t('laundry.batches.claimLine', { count: l.to_claim }), l.found && t('laundry.batches.foundOf', { count: l.found }), l.lost && t('laundry.batches.lostOf', { count: l.lost }), l.waiting && t('laundry.batches.waitingOf', { count: l.waiting })].filter(Boolean).join(' · ')}</p>
            {editable && l.to_claim > 0 && <Answer key={l.to_claim} batch={batch} line={l} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

const OUTCOMES = ['rendu', 'perdu'] as const

function Answer({ batch, line }: { batch: LinenBatch; line: Line }) {
  const { t } = useTranslation()
  const places = usePlaces()
  // La même réponse, renvoyée après une coupure, ne compte qu'une fois.
  const [gesture] = useState(() => crypto.randomUUID())
  const [outcome, setOutcome] = useState<(typeof OUTCOMES)[number]>('rendu')
  const [quantity, setQuantity] = useState(String(line.to_claim))
  const [place, setPlace] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const clean = places.data?.filter((p) => p.state === 'propre') ?? []
  const target = place ?? only(clean)
  const back = outcome === 'rendu'
  const save = useOrgMutation(() => ({
    path: `laundry/batches/${batch.id}/settle`, here: true, body: { gesture_id: gesture, line_id: line.id, outcome, quantity: pieces(quantity), ...(back ? { clean_place_id: target } : { reason }) },
  }))
  return (
    <form aria-label={t('laundry.batches.recordOf', { name: line.linen })} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <Select label={t('laundry.batches.answer')} value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>{OUTCOMES.map((o) => <option key={o} value={o}>{t(`laundry.batches.outcomes.${o}`)}</option>)}</Select>
      <Field label={t('laundry.quantity')} className="w-24" required inputMode="numeric" pattern="[1-9][0-9]*" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
      {back ? <PlacePick label={t('laundry.batches.cleanPlace')} places={clean} value={target} onChange={setPlace} />
        : <Field label={t('laundry.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />}
      <Button type="submit" className="min-h-11" disabled={!pieces(quantity) || (back ? !target : !reason.trim()) || save.isPending}>{t('laundry.batches.record')}</Button>
      <ErrorMessage error={places.error ?? save.error} />
    </form>
  )
}

function Closing({ batch }: { batch: LinenBatch }) {
  const { t } = useTranslation()
  // Vide : aucun produit ; sans valeur : un produit reste à compléter.
  const [washing, setWashing] = useState<object | null>({})
  const close = useOrgMutation(() => ({ path: `laundry/batches/${batch.id}/close`, here: true, body: { version: batch.version, ...washing } }))
  if (batch.obstacles.length > 0) {
    return (
      <div className="space-y-2">
        <p className="font-semibold">{t('laundry.batches.obstacles')}</p>
        <ul className="list-disc pl-5">{batch.obstacles.map((o) => <li key={o}>{o}</li>)}</ul>
        <Link className="underline" to="/linge/mouvements">{t('laundry.batches.approveAt')}</Link>
      </div>
    )
  }
  return (
    <div className="space-y-3">
      {!batch.outside && <Products weight={batch.weight} onChange={setWashing} />}
      <p>{t('laundry.batches.closeHelp')}</p>
      <ErrorMessage error={close.error} />
      <Button variant="primary" className="min-h-11" disabled={!washing || close.isPending} onClick={() => close.mutate(undefined)}>{t('laundry.batches.close')}</Button>
    </div>
  )
}

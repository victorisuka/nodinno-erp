import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { COUNT_TONES, count, moment, pieces, useBoard, useTypes, type LinenCount, type LinenCountRow, type Page } from './model'
import { LinenPage, Pager, ReasonAction } from './shared'

type Line = LinenCount['lines'][number]

/** Inventaires du linge, lieu par lieu (E193). */
export function LinenCountsPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [page, setPage] = useState(1)
  const [place, setPlace] = useState<string | null>(null)
  const list = useHereQuery<Page<LinenCountRow>>(`laundry/counts?page=${page}`)
  const board = useBoard()
  const open = useOrgMutation<LinenCount>(() => ({ path: 'laundry/counts', here: true, body: { place_id: place } }), (c) => navigate(`/linge/inventaires/${c.id}`))
  return (
    <LinenPage title={t('menu.laundry.counts')} subtitle={t('laundry.counts.help')} loading={list.isPending} error={list.error}
      actions={canHere('linen.count') && place === null && <Button variant="primary" onClick={() => setPlace('')}>{t('laundry.counts.new')}</Button>}>
      {place !== null && (
        <form className="card space-y-3" onSubmit={(e) => { e.preventDefault(); open.mutate(undefined) }}>
          <CardTitle action={<Button onClick={() => setPlace(null)}>{t('common.cancel')}</Button>}>{t('laundry.counts.new')}</CardTitle>
          <Select label={t('laundry.place')} required value={place} onChange={(e) => setPlace(e.target.value)}>
            <option value="">{t('laundry.choose')}</option>
            {board.data?.places.filter((p) => !p.counting).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
          <p className="text-sm text-neutral-600">{t('laundry.counts.keepMoving')}</p>
          <ErrorMessage error={open.error} />
          <Button type="submit" variant="primary" className="min-h-11" disabled={!place || open.isPending}>{t('laundry.counts.start')}</Button>
        </form>
      )}
      {list.data?.results.length === 0 && <p>{t('laundry.counts.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((c) => (
          <li key={c.id} className="space-y-1 py-2">
            <p className="flex flex-wrap items-center gap-2"><Link className="font-semibold underline" to={`/linge/inventaires/${c.id}`}>{t('laundry.counts.title', { number: c.number })}</Link> <span>{c.place}</span> <Badge tone={COUNT_TONES[c.status]}>{t(`laundry.counts.statuses.${c.status}`)}</Badge></p>
            <p className="text-sm text-neutral-600">{t('laundry.counts.opened', { date: moment(c.opened_at), name: c.opened_by ?? '—' })}{c.closed_at && ` · ${t('laundry.counts.closed', { date: moment(c.closed_at), name: c.closed_by ?? '—' })}`}</p>
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </LinenPage>
  )
}

/** Une feuille : comptage à l'aveugle, puis écarts, motifs et décision. */
export function LinenCountPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { canHere } = useOrganisation()
  const query = useHereQuery<LinenCount>(`laundry/counts/${id}`)
  const sheet = query.data
  const approver = canHere('linen.approve_count')
  return (
    <LinenPage back="/linge/inventaires" title={sheet ? t('laundry.counts.titleIn', { number: sheet.number, place: sheet.place }) : t('menu.laundry.counts')} loading={query.isPending} error={query.error}
      subtitle={sheet && t('laundry.counts.opened', { date: moment(sheet.opened_at), name: sheet.opened_by ?? '—' })}>
      {sheet && (
        <>
          <p><Badge tone={COUNT_TONES[sheet.status]}>{t(`laundry.counts.statuses.${sheet.status}`)}</Badge></p>
          {sheet.reason && <p>{t('laundry.counts.cancelledFor', { reason: sheet.reason })}</p>}
          {sheet.status === 'ouvert' ? <Counting sheet={sheet} editable={canHere('linen.count')} /> : <Gaps sheet={sheet} editable={sheet.status === 'a_valider' && canHere('linen.count')} />}
          {sheet.status === 'a_valider' && (approver && !sheet.took_part ? <Decision sheet={sheet} /> : <p>{t(approver ? 'laundry.counts.otherPerson' : 'laundry.counts.waitingManager')}</p>)}
          {approver && (sheet.status === 'ouvert' || sheet.status === 'a_valider') && <ReasonAction path={`laundry/counts/${sheet.id}/cancel`} label={t('laundry.counts.cancel')} confirm={t('laundry.counts.confirmCancel')} help={t('laundry.counts.cancelHelp')} />}
        </>
      )}
    </LinenPage>
  )
}

function Counting({ sheet, editable }: { sheet: LinenCount; editable: boolean }) {
  const { t } = useTranslation()
  const types = useTypes()
  const [extra, setExtra] = useState<string[]>([])
  const submit = useOrgMutation(() => ({ path: `laundry/counts/${sheet.id}/submit`, here: true, method: 'POST' }))
  const listed = new Set(sheet.lines.map((l) => l.linen_type_id))
  const added: Line[] = (types.data ?? []).filter((row) => extra.includes(row.id) && !listed.has(row.id))
    .map((row) => ({ linen_type_id: row.id, linen: row.label, counted: null, counted_by: null, note: '', expected: null, gap: null, needs_reason: false, value: null }))
  const others = (types.data ?? []).filter((row) => !listed.has(row.id) && !extra.includes(row.id))
  const done = sheet.lines.filter((l) => l.counted !== null).length
  const left = sheet.lines.length - done
  return (
    <div className="space-y-4">
      <p>{t('laundry.counts.progress', { done, total: sheet.lines.length })}</p>
      {sheet.lines.length + added.length === 0 && <p>{t('laundry.counts.empty')}</p>}
      <ul className="card divide-y">{[...added, ...sheet.lines].map((l) => <CountLine key={l.linen_type_id} id={sheet.id} line={l} editable={editable} />)}</ul>
      {editable && others.length > 0 && (
        <Select label={t('laundry.counts.addType')} value="" onChange={(e) => { if (e.target.value) setExtra([...extra, e.target.value]) }}>
          <option value="">{t('laundry.choose')}</option>
          {others.map((row) => <option key={row.id} value={row.id}>{row.label}</option>)}
        </Select>
      )}
      {editable && (
        <div className="space-y-2">
          {done > 0 && left > 0 && <p>{t('laundry.counts.left', { count: left })}</p>}
          <ErrorMessage error={submit.error} />
          <Button variant="primary" className="min-h-11" disabled={!done || submit.isPending} onClick={() => submit.mutate(undefined)}>{t('laundry.counts.submit')}</Button>
        </div>
      )}
    </div>
  )
}

/** Chaque type s'enregistre seul : plusieurs personnes comptent ensemble sans s'effacer. */
function CountLine({ id, line, editable }: { id: string; line: Line; editable: boolean }) {
  const { t } = useTranslation()
  const [typed, setTyped] = useState<string | null>(null)
  const value = typed ?? (line.counted === null ? '' : String(line.counted))
  const save = useOrgMutation<LinenCount, number | null>((counted) => ({ path: `laundry/counts/${id}/lines`, method: 'PUT', here: true, body: { lines: [{ linen_type_id: line.linen_type_id, counted }] } }), () => setTyped(null))
  return (
    <li className="py-2">
      <form aria-label={line.linen} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(pieces(value)) }}>
        <div className="min-w-40 flex-1 self-center">
          <p className="font-semibold">{line.linen}</p>
          <p className="text-sm text-neutral-600">{line.counted === null ? t('laundry.counts.notCounted') : t('laundry.counts.countedBy', { quantity: count(line.counted), name: line.counted_by ?? '—' })}</p>
        </div>
        {editable && (
          <>
            <Field label={t('laundry.counts.counted')} className="w-28" inputMode="numeric" pattern="[0-9]*" value={value} onChange={(e) => setTyped(e.target.value)} />
            <Button type="submit" className="min-h-11" variant={typed === null ? 'secondary' : 'primary'} disabled={typed === null || (value.trim() !== '' && pieces(value) === null) || save.isPending} aria-label={t('laundry.counts.saveNamed', { name: line.linen })}>{t('profile.save')}</Button>
          </>
        )}
      </form>
      <ErrorMessage error={save.error} />
    </li>
  )
}

function Gaps({ sheet, editable }: { sheet: LinenCount; editable: boolean }) {
  const { t } = useTranslation()
  const gaps = sheet.lines.filter((l) => l.gap)
  const uncounted = sheet.lines.filter((l) => l.counted === null)
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.counts.gaps')}</CardTitle>
      {sheet.status !== 'annule' && gaps.length === 0 && <p>{t('laundry.counts.noGap')}</p>}
      {uncounted.length > 0 && <p>{t('laundry.counts.unchanged', { names: uncounted.map((l) => l.linen).join(', ') })}</p>}
      <ul className="divide-y">
        {gaps.map((l) => (
          <li key={l.linen_type_id} className="space-y-2 py-2">
            <p className="flex flex-wrap items-center gap-2">
              <strong>{l.linen}</strong>
              <Badge tone={l.gap! < 0 ? 'critical' : 'info'}>{l.gap! > 0 ? '+' : ''}{count(l.gap!)}</Badge>
              {l.value !== null && <span className="text-neutral-600">{amount(l.value, sheet.currency)}</span>}
            </p>
            <p className="text-sm text-neutral-600">{t('laundry.counts.versus', { expected: count(l.expected!), counted: count(l.counted!) })}{l.note && ` · ${l.note}`}</p>
            {editable && <GapReason id={sheet.id} line={l} />}
          </li>
        ))}
      </ul>
      {sheet.closed_at && <p className="text-sm text-neutral-600">{t('laundry.counts.closed', { date: moment(sheet.closed_at), name: sheet.closed_by ?? '—' })}</p>}
    </section>
  )
}

function GapReason({ id, line }: { id: string; line: Line }) {
  const { t } = useTranslation()
  const [note, setNote] = useState<string | null>(line.needs_reason ? '' : null)
  const save = useOrgMutation<LinenCount>(() => ({ path: `laundry/counts/${id}/lines`, method: 'PUT', here: true, body: { lines: [{ linen_type_id: line.linen_type_id, note }] } }), () => setNote(null))
  if (note === null) return <Button aria-label={t('laundry.counts.explainNamed', { name: line.linen })} onClick={() => setNote(line.note)}>{t(line.note ? 'laundry.counts.changeReason' : 'laundry.counts.explain')}</Button>
  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <Field label={t('laundry.counts.why')} aria-label={t('laundry.counts.whyNamed', { name: line.linen })} required maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
      <Button type="submit" className="min-h-11" disabled={!note.trim() || save.isPending} aria-label={t('laundry.counts.saveNamed', { name: line.linen })}>{t('profile.save')}</Button>
      <ErrorMessage error={save.error} />
    </form>
  )
}

function Decision({ sheet }: { sheet: LinenCount }) {
  const { t } = useTranslation()
  const decide = useOrgMutation<LinenCount, 'approve' | 'reopen'>((what) => ({ path: `laundry/counts/${sheet.id}/${what}`, here: true, body: { version: sheet.version } }))
  const silent = sheet.lines.some((l) => l.needs_reason)
  return (
    <div className="space-y-3">
      <p>{t(silent ? 'laundry.counts.reasonsFirst' : 'laundry.counts.decisionHelp')}</p>
      <ErrorMessage error={decide.error} />
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" className="min-h-11" disabled={silent || decide.isPending} onClick={() => decide.mutate('approve')}>{t('laundry.counts.approve')}</Button>
        <Button className="min-h-11" disabled={decide.isPending} onClick={() => decide.mutate('reopen')}>{t('laundry.counts.reopen')}</Button>
      </div>
    </div>
  )
}

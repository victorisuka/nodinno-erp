import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { DiscardForm, MoveForm } from './Gestures'
import { DISCARD_TONES, KINDS, count, moment, useBoard, type LinenDiscard, type LinenMovement, type Page } from './model'
import { LinenPage, Pager, ReasonAction } from './shared'

const GESTURES = ['deplacer', 'entrer', 'sortir'] as const
const LABELS = { deplacer: 'move', entrer: 'enter', sortir: 'discard' } as const

/** Déplacer, mettre en circulation, sortir ; puis ce qui a été fait (E191). */
export function LinenMovementsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [message, setMessage] = useState('')
  const board = useBoard()
  const gesture = canHere('linen.move') ? params.get('geste') : null
  const choose = (value: string | null) => { setMessage(''); setParams(value ? { geste: value } : {}, { replace: true }) }
  const done = (text: string) => { choose(null); setMessage(text) }
  return (
    <LinenPage title={t('menu.laundry.movements')} subtitle={t('laundry.movementsHelp')} loading={board.isPending} error={board.error}
      actions={canHere('linen.move') && !gesture && GESTURES.map((g) => <Button key={g} variant={g === 'deplacer' ? 'primary' : 'secondary'} onClick={() => choose(g)}>{t(`laundry.${LABELS[g]}`)}</Button>)}>
      {message && <p role="status">{message}</p>}
      {board.data && (gesture === 'deplacer' || gesture === 'entrer') && <MoveForm key={gesture} board={board.data} entering={gesture === 'entrer'} onCancel={() => choose(null)} onDone={() => done(t('laundry.saved'))} />}
      {board.data && gesture === 'sortir' && <DiscardForm board={board.data} onCancel={() => choose(null)} onDone={(row) => done(t(row.status === 'sortie' ? 'laundry.saved' : 'laundry.asked'))} />}
      <Discards />
      <History />
    </LinenPage>
  )
}

function Discards() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [all, setAll] = useState(false)
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<LinenDiscard>>(`laundry/discards?page=${page}${all ? '' : '&status=a_approuver'}`)
  const approve = useOrgMutation<unknown, string>((id) => ({ path: `laundry/discards/${id}/approve`, here: true, method: 'POST' }))
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.discards')}</CardTitle>
      <label className="flex gap-2"><input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); setPage(1) }} /> {t('laundry.showDecided')}</label>
      <ErrorMessage error={list.error ?? approve.error} />
      {list.data?.results.length === 0 && <p>{t(all ? 'laundry.noDiscard' : 'laundry.noWaiting')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-2 py-2">
            <p className="flex flex-wrap items-center gap-2"><strong>{t('laundry.lineOf', { quantity: count(row.quantity), name: row.linen })}</strong> <span>{row.place}</span> <Badge tone={DISCARD_TONES[row.status]}>{t(`laundry.discardStatuses.${row.status}`)}</Badge></p>
            <p className="text-sm text-neutral-600">{t(`laundry.causes.${row.cause}`)} · {row.reason} · {t('laundry.byAt', { name: row.requested_by ?? '—', date: moment(row.requested_at) })}</p>
            {row.decided_at && <p className="text-sm text-neutral-600">{t(row.status === 'refusee' ? 'laundry.refusedBy' : 'laundry.approvedBy', { name: row.decided_by ?? '—', date: moment(row.decided_at), reason: row.refusal })}</p>}
            {row.status === 'a_approuver' && canHere('linen.discard') && (row.mine ? <p className="text-sm">{t('laundry.askedByYou')}</p> : (
              <div className="flex flex-wrap gap-2">
                <Button variant="primary" className="min-h-11" aria-label={t('laundry.approveNamed', { name: row.linen })} disabled={approve.isPending} onClick={() => approve.mutate(row.id)}>{t('laundry.approve')}</Button>
                <ReasonAction path={`laundry/discards/${row.id}/refuse`} label={t('laundry.refuse')} named={t('laundry.refuseNamed', { name: row.linen })} confirm={t('laundry.confirmRefuse')} help={t('laundry.refuseHelp')} />
              </div>
            ))}
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

function History() {
  const { t } = useTranslation()
  const board = useBoard()
  const [filters, setFilters] = useState({ linen_type: '', place: '', kind: '' })
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ page: String(page), ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) })
  const list = useHereQuery<Page<LinenMovement>>(`laundry/movements?${query}`)
  const set = (values: Partial<typeof filters>) => { setFilters({ ...filters, ...values }); setPage(1) }
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.history')}</CardTitle>
      <div className="grid gap-4 sm:grid-cols-3">
        <Select label={t('laundry.linen')} value={filters.linen_type} onChange={(e) => set({ linen_type: e.target.value })}>
          <option value="">{t('laundry.any')}</option>
          {board.data?.types.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
        </Select>
        <Select label={t('laundry.place')} value={filters.place} onChange={(e) => set({ place: e.target.value })}>
          <option value="">{t('laundry.any')}</option>
          {board.data?.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        <Select label={t('laundry.kind')} value={filters.kind} onChange={(e) => set({ kind: e.target.value })}>
          <option value="">{t('laundry.any')}</option>
          {KINDS.map((k) => <option key={k} value={k}>{t(`laundry.kinds.${k}`)}</option>)}
        </Select>
      </div>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('laundry.noMovement')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="space-y-1 py-2">
            <p className="flex flex-wrap items-center gap-2">
              <strong>{t('laundry.lineOf', { quantity: count(row.quantity), name: row.linen })}</strong>
              <Badge>{t(row.cause ? `laundry.causes.${row.cause}` : `laundry.kinds.${row.kind}`)}</Badge>
              {row.reversed && <Badge tone="critical">{t('laundry.reversed')}</Badge>}
            </p>
            <p>{row.from_place && row.to_place ? t('laundry.route', { from: row.from_place, to: row.to_place }) : row.to_place ? t('laundry.into', { place: row.to_place }) : t('laundry.outOf', { place: row.from_place })}</p>
            <p className="text-sm text-neutral-600">{t('laundry.byAt', { name: row.created_by ?? '—', date: moment(row.created_at) })}{row.note && ` · ${row.note}`}</p>
            {row.reversible && <ReasonAction path={`laundry/movements/${row.id}/reverse`} label={t('laundry.reverse')} named={t('laundry.reverseNamed', { name: row.linen })} confirm={t('laundry.confirmReverse')} help={t('laundry.reverseHelp')} />}
          </li>
        ))}
      </ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

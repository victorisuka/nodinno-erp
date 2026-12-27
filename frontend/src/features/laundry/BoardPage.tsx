import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { STATES, count, useBoard, type LinenBoard, type LinenDiscard, type Page } from './model'
import { PurchaseForm } from './PurchaseForm'
import { LinenPage } from './shared'

/** Où est le linge, et ce qu'il en manque (E190). */
export function LinenBoardPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const board = useBoard()
  const waiting = useHereQuery<Page<LinenDiscard>>('laundry/discards?status=a_approuver')
  const data = board.data
  const [buying, setBuying] = useState(false)
  const [asked, setAsked] = useState('')
  const short = data?.types.some((row) => row.missing)
  return (
    <LinenPage wide title={t('menu.laundry.board')} subtitle={t('laundry.boardHelp')} loading={board.isPending} error={board.error}
      actions={canHere('linen.move') && !!data?.types.length && (
        <>
          {short && !buying && <Button onClick={() => { setAsked(''); setBuying(true) }}>{t('laundry.purchase.ask')}</Button>}
          <LinkButton to="/linge/mouvements?geste=sortir">{t('laundry.discard')}</LinkButton>
          <LinkButton to="/linge/mouvements?geste=entrer">{t('laundry.enter')}</LinkButton>
          <LinkButton variant="primary" to="/linge/mouvements?geste=deplacer">{t('laundry.move')}</LinkButton>
        </>
      )}>
      {!!waiting.data?.count && (
        <p role="note" className="text-amber-800">
          {t('laundry.discardsWaiting', { count: waiting.data.count })} <Link className="font-semibold underline" to="/linge/mouvements">{t('laundry.seeDiscards')}</Link>
        </p>
      )}
      {!!data && data.late_batches + data.to_claim > 0 && (
        <p role="note" className="text-amber-800">
          {[data.late_batches && t('laundry.batches.lateCount', { count: data.late_batches }), data.to_claim && t('laundry.batches.claimCount', { count: data.to_claim })].filter(Boolean).join(' ')} <Link className="font-semibold underline" to="/linge/lots">{t('laundry.batches.see')}</Link>
        </p>
      )}
      {asked && <p role="status">{t('laundry.purchase.sent', { number: asked })}</p>}
      {buying && data && <PurchaseForm board={data} onDone={(number) => { setBuying(false); setAsked(number) }} onCancel={() => setBuying(false)} />}
      {data?.cleaning.automatic && (
        <section className="space-y-2">
          <CardTitle>{t('laundry.cleaning.title')}</CardTitle>
          <p>{t('laundry.cleaning.rooms', { count: data.cleaning.rooms })}</p>
          {data.cleaning.problems.length > 0 && <ul className="text-amber-800">{data.cleaning.problems.map((p) => <li key={p.room}>{t('laundry.cleaning.problem', { room: p.room, problem: p.problem })}</li>)}</ul>}
        </section>
      )}
      {data && (data.types.length ? <><Types data={data} /><Places data={data} /><Losses data={data} /></> : (
        <p>{t('laundry.noType')} {canHere('laundry_config.manage') && <Link className="underline" to="/reglages-linge">{t('laundry.addTypes')}</Link>}</p>
      ))}
    </LinenPage>
  )
}

function Types({ data }: { data: LinenBoard }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.byType')}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm tabular-nums">
          <thead>
            <tr>
              <th className="py-2 pr-4">{t('laundry.linen')}</th>
              {STATES.map((s) => <th key={s} className="px-3 py-2 text-right">{t(`laundry.states.${s}`)}</th>)}
              <th className="px-3 py-2 text-right">{t('laundry.total')}</th>
              <th className="py-2 pl-3 text-right">{t('laundry.need')}</th>
            </tr>
          </thead>
          <tbody>
            {data.types.map((row) => (
              <tr key={row.id} className="border-t">
                <td className="min-w-32 py-2 pr-4">
                  <p className="flex flex-wrap items-center gap-2">
                    <strong>{row.name}</strong>
                    {row.missing !== null && (row.missing > 0
                      ? <Badge tone="warning">{t('laundry.missing', { count: row.missing })}</Badge>
                      : <Badge tone="good">{t('laundry.enough')}</Badge>)}
                  </p>
                  {row.asked.map((a) => <span key={a.number} className="block text-neutral-600">{t('laundry.purchase.pending', { count: a.quantity, number: a.number })}</span>)}
                  {row.waiting > 0 && <span className="block text-neutral-600">{t('laundry.leaving', { count: row.waiting })}</span>}
                </td>
                {row.states.map((s) => <td key={s.state} className={`px-3 text-right ${s.quantity ? '' : 'text-neutral-400'}`}>{count(s.quantity)}</td>)}
                <td className="px-3 text-right font-semibold">{count(row.total)}</td>
                <td className="py-2 pl-3 text-right">{row.need === null ? <span className="text-neutral-600">{t('laundry.noNeed')}</span> : count(row.need)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** Ce qui manque au retour du lavage, par prestataire ou buanderie. */
function Losses({ data }: { data: LinenBoard }) {
  const { t } = useTranslation()
  if (data.losses.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.batches.losses')}</CardTitle>
      <ul className="divide-y">
        {data.losses.map((row) => (
          <li key={row.name} className="py-2">
            <p className="flex flex-wrap items-center gap-2">
              <strong>{row.name}</strong> <Badge tone={row.high ? 'critical' : 'neutral'}>{t('laundry.batches.rate', { percent: Number(row.percent).toLocaleString('fr-FR') })}</Badge>
              {row.high && <span className="text-sm font-semibold text-red-800">{t('laundry.batches.high')}</span>}
            </p>
            <p className="text-sm text-neutral-600">{t('laundry.batches.lossDetail', { sent: count(row.sent), missing: count(row.missing), damaged: count(row.damaged) })}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Places({ data }: { data: LinenBoard }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('laundry.byPlace')}</CardTitle>
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {STATES.flatMap((s) => data.places.filter((p) => p.state === s)).map((place) => (
          <li key={place.id} className="space-y-2 rounded-lg border p-4">
            <p className="flex flex-wrap items-center gap-2"><strong>{place.name}</strong> <Badge>{t(`laundry.states.${place.state}`)}</Badge>{place.counting && <Badge tone="info">{t('laundry.counting')}</Badge>}</p>
            {place.lines.length === 0 ? <p className="text-sm text-neutral-600">{t('laundry.emptyPlace')}</p> : (
              <ul className="text-sm">
                {data.types.map((row) => ({ row, line: place.lines.find((l) => l.linen_type_id === row.id) })).map(({ row, line }) => line && <li key={row.id} className="flex justify-between gap-3"><span>{row.name}</span> <span className="tabular-nums">{count(line.quantity)}</span></li>)}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

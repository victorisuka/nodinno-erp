import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, ErrorMessage } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Tick } from '@/features/maintenance/shared'
import { imageUrl } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import { showDates } from '@/lib/dates'
import { shown, span } from './model'
import { useBookingAct, type SheetEntry } from './sheet'

const KINDS: SheetEntry['kind'][] = ['allergie', 'personnes', 'espace', 'prestation', 'chambres', 'materiel', 'personnel', 'consigne', 'etape']

/** Lignes d'une fiche, par nature : les allergies d'abord, toujours. */
export function SheetEntries({ bookingId, entries, changed, live }: {
  bookingId: string; entries: SheetEntry[]; /** Clés des lignes à signaler. */ changed?: Set<string>; /** Les étapes se cochent. */ live?: boolean
}) {
  const { t } = useTranslation()
  return KINDS.map((kind) => {
    const rows = entries.filter((e) => e.kind === kind)
    if (rows.length === 0) return null
    return (
      <div key={kind} className={cn('space-y-1', kind === 'allergie' && 'rounded border-2 border-red-700 bg-red-50 p-3')}>
        <h3 className={cn('text-sm font-semibold', kind === 'allergie' && 'text-red-800')}>{t(`banquets.sheet.kinds.${kind}`)}</h3>
        <ul className="divide-y">
          {rows.map((row) => (
            <li key={row.key} className="flex flex-wrap items-center gap-2 py-1.5">
              {changed?.has(row.key) && <Badge tone="warning">{t('banquets.sheet.changed')}</Badge>}
              {kind === 'etape' && live ? <Step bookingId={bookingId} row={row} /> : <EntryText row={row} />}
              {kind === 'espace' && row.space_id && <Plan bookingId={bookingId} spaceId={row.space_id} name={row.label} />}
              {row.done && <span className="text-sm text-neutral-600">{t('banquets.sheet.doneBy', { name: row.done.by, date: shown(row.done.at) })}</span>}
            </li>
          ))}
        </ul>
      </div>
    )
  })
}

export function EntryText({ row }: { row: SheetEntry }) {
  const { t } = useTranslation()
  const count = (row.quantity ?? '').replace('.', ',')
  if (row.kind === 'personnes') return <strong>{t('banquets.sheet.guests', { count: Number(row.quantity) })}</strong>
  if (row.kind === 'allergie') return <span><strong>{row.label}</strong> : {t('banquets.people', { count: Number(row.quantity) })}</span>
  if (row.kind === 'espace') {
    return (
      <span>
        <strong>{row.label}</strong>, {row.starts_at && row.ends_at && span(row.starts_at, row.ends_at)}
        <span className="block text-sm text-neutral-600">
          {row.layout && t(`banquets.layouts.${row.layout}`)}, {t('banquets.people', { count: Number(row.quantity) })} · {row.held_from && row.held_to && t('banquets.heldWith', { span: span(row.held_from, row.held_to) })}
        </span>
      </span>
    )
  }
  if (row.kind === 'personnel') return <span><strong>{t('banquets.people', { count: Number(row.quantity) })}</strong> : {row.label}{row.starts_at && row.ends_at && <span className="text-sm text-neutral-600"> ({span(row.starts_at, row.ends_at)})</span>}</span>
  if (row.kind === 'materiel') return <span>{count} × {row.label} <span className="text-sm text-neutral-600">({row.space})</span></span>
  if (row.kind === 'chambres') return <span>{count} × {row.label}{row.on_date && row.to_date && <span className="text-sm text-neutral-600"> ({showDates(row.on_date)} → {showDates(row.to_date)})</span>}</span>
  if (row.kind === 'prestation') return <span>{count} × {row.label} {row.on_date && <span className="text-sm text-neutral-600">({showDates(row.on_date)})</span>}</span>
  return <span className="whitespace-pre-line">{row.starts_at && <strong className="tabular-nums">{shown(row.starts_at)} </strong>}{row.label}</span>
}

function Step({ bookingId, row }: { bookingId: string; row: SheetEntry }) {
  const act = useBookingAct(bookingId)
  return (
    <>
      <Tick label={`${row.starts_at ? shown(row.starts_at) : ''} ${row.label}`} checked={!!row.done} onChange={(done) => act.mutate({ path: '/sheet/steps', body: { key: row.key, done } })} />
      <ErrorMessage error={act.error} />
    </>
  )
}

function Plan({ bookingId, spaceId, name }: { bookingId: string; spaceId: string; name: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [failure, setFailure] = useState<unknown>(null)
  const [none, setNone] = useState(false)
  if (none) return <span className="text-sm text-neutral-600">{t('banquets.sheet.noPlan')}</span>
  return (
    <>
      <button type="button" className="min-h-11 text-sm underline" aria-label={t('banquets.sheet.planOf', { name })} onClick={() => {
        setFailure(null)
        imageUrl(`events/bookings/${bookingId}/sheet/plans/${spaceId}`, { organisationId, establishmentId }).then((url) => (url ? window.open(url, '_blank', 'noopener') : setNone(true)), setFailure)
      }}>{t('banquets.openPlan')}</button>
      <ErrorMessage error={failure} />
    </>
  )
}

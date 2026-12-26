import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount, openPdf } from '@/features/socle/billing'
import { STATUS_TONES, period, shown } from './model'
import { LIVE, useBookingAct, type Sheet, type SheetPart } from './sheet'
import { SheetEditor } from './SheetEditor'
import { EntryText, SheetEntries } from './SheetEntries'

/** E204 : la fiche d'exécution. Chaque équipe y lit sa partie et confirme sa lecture. */
export function SheetPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Sheet>(`events/bookings/${id}/sheet`)
  const prepare = useBookingAct<Sheet>(id)
  if (!establishmentId) return <AdminPage title={t('banquets.sheet.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  return (
    <AdminPage title={data?.title ?? t('banquets.sheet.title')} back="/banquets/fiches" loading={found.isPending} error={found.error}
      actions={data?.can_prepare && !data.draft && <Button variant="primary" disabled={prepare.isPending} onClick={() => prepare.mutate({ path: '/sheet' })}>{t(data.number === null ? 'banquets.sheet.prepare' : 'banquets.sheet.prepareNext')}</Button>}>
      {data && (
        <>
          <ErrorMessage error={prepare.error} />
          <Summary data={data} />
          {data.draft && <SheetEditor key={`${data.draft.number}-${data.draft.version}`} data={data} draft={data.draft} />}
          {data.parts.map((part) => <Part key={part.team} data={data} part={part} />)}
        </>
      )}
    </AdminPage>
  )
}

function Summary({ data }: { data: Sheet }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <section className="space-y-2">
      <p className="flex flex-wrap items-center gap-2">
        {canHere('event.view') ? <Link className="underline" to={`/banquets/dossiers/${data.booking_id}`}>{data.booking_number}</Link> : <span>{data.booking_number}</span>}
        <Badge tone={STATUS_TONES[data.status]}>{t(`banquets.statuses.${data.status}`)}</Badge>
        {data.number !== null && <Badge>{t('banquets.sheet.version', { number: data.number })}</Badge>}
      </p>
      <p>{[t(`banquets.types.${data.type}`), period(data), data.customer].join(' · ')}</p>
      {data.contact_name && <p>{t('banquets.sheet.contact', { name: data.contact_name })} {data.contact_phone && <a className="underline" href={`tel:${data.contact_phone}`}>{data.contact_phone}</a>}</p>}
      {data.owner && <p>{t('banquets.owner')} : {data.owner}</p>}
      {data.published_at ? <p className="text-sm text-neutral-600">{t('banquets.sheet.published', { date: shown(data.published_at), name: data.published_by })}</p> : <p>{t('banquets.sheet.neverHelp')}</p>}
      {data.stale && <p role="status" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm">{t(canHere('event_sheet.edit') ? 'banquets.sheet.staleHelp' : 'banquets.sheet.staleReader')}</p>}
      {data.billing && <p className="text-sm">{t('banquets.sheet.billing', { total: amount(data.billing.total, data.billing.currency), paid: amount(data.billing.paid, data.billing.currency), left: amount(data.billing.left, data.billing.currency) })}</p>}
    </section>
  )
}

function Part({ data, part }: { data: Sheet; part: SheetPart }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const act = useBookingAct<Sheet>(data.booking_id)
  const [failure, setFailure] = useState<unknown>(null)
  const live = LIVE(data.status)
  const removed = part.changes.filter((c) => c.change === 'retiree')
  const changed = new Set(part.changes.flatMap((c) => (c.after ? [c.after.key] : [])))
  return (
    <section className="space-y-4">
      <CardTitle action={part.entries.length > 0 && <Button aria-label={t('banquets.sheet.printNamed', { name: t(`banquets.sheet.teams.${part.team}`) })} onClick={() => {
        setFailure(null)
        openPdf(`events/bookings/${data.booking_id}/sheet/pdf?team=${part.team}`, { organisationId, establishmentId }).catch(setFailure)
      }}>{t('banquets.sheet.print')}</Button>}>{t(`banquets.sheet.teams.${part.team}`)}</CardTitle>
      <ErrorMessage error={failure} />
      {part.entries.length === 0 && <p>{t('banquets.sheet.emptied')}</p>}
      <SheetEntries bookingId={data.booking_id} entries={part.entries} changed={changed} live={live && (part.mine || canHere('event_sheet.edit') || canHere('event_sheet.execute'))} />
      {part.changes.length > 0 && (
        <div className="space-y-1 rounded border border-amber-300 bg-amber-50 p-3 text-sm">
          <h3 className="font-semibold">{t('banquets.sheet.changes')}</h3>
          <ul className="space-y-1">
            {part.changes.filter((c) => c.change === 'changee').map((c) => c.before && c.after && <li key={c.after.key}><s><EntryText row={c.before} /></s> → <EntryText row={c.after} /></li>)}
            {part.changes.filter((c) => c.change === 'ajoutee').map((c) => c.after && <li key={c.after.key}>{t('banquets.sheet.added')} <EntryText row={c.after} /></li>)}
            {removed.map((c) => c.before && <li key={c.before.key}>{t('banquets.sheet.removed')} <s><EntryText row={c.before} /></s></li>)}
          </ul>
        </div>
      )}
      {(live || part.acks.length > 0) && <Reading part={part} />}
      <ErrorMessage error={act.error} />
      {live && part.mine && !part.read && <Button variant="primary" className="min-h-11" disabled={act.isPending} onClick={() => act.mutate({ path: '/sheet/acknowledge', body: { number: data.number, team: part.team } })}>{t('banquets.sheet.acknowledge', { number: data.number })}</Button>}
    </section>
  )
}

function Reading({ part }: { part: SheetPart }) {
  const { t } = useTranslation()
  if (part.acks.length > 0) return <p className="text-sm">{t('banquets.sheet.readBy', { list: part.acks.map((a) => `${a.by} (${shown(a.at)})`).join(', ') })}</p>
  if (part.members.length === 0) return <p className="text-sm text-red-700">{t('banquets.sheet.noMember')}</p>
  return <p className="text-sm text-amber-800">{t('banquets.sheet.unread', { names: part.members.map((m) => m.name).join(', ') })}</p>
}

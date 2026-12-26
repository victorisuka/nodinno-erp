import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { STATUS_TONES, period } from './model'
import type { SheetRow } from './sheet'

/** Fiches des événements vendus ; une équipe n'y trouve que celles qui la regardent. */
export function SheetsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<SheetRow[]>('events/sheets')
  const title = t('menu.banquets.sheets')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const all = canHere('event_sheet.edit') || canHere('event_sheet.execute')
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}>
      {found.data?.length === 0 && <p>{t(all ? 'banquets.sheet.noneSold' : 'banquets.sheet.noneMine')}</p>}
      {found.data && found.data.length > 0 && <ul className="divide-y">{found.data.map((row) => <SheetLine key={row.booking_id} row={row} />)}</ul>}
    </AdminPage>
  )
}

function SheetLine({ row }: { row: SheetRow }) {
  const { t } = useTranslation()
  const names = (teams: SheetRow['waiting']) => teams.map((team) => t(`banquets.sheet.teams.${team}`)).join(', ')
  return (
    <li className="space-y-1 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Link className="font-semibold underline" to={`/banquets/fiches/${row.booking_id}`}>{row.title}</Link>
        <Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge>
        {row.number === null ? <Badge tone="warning">{t('banquets.sheet.never')}</Badge> : <Badge>{t('banquets.sheet.version', { number: row.number })}</Badge>}
        {row.to_read.length > 0 && <Badge tone="critical">{t('banquets.sheet.toRead')}</Badge>}
        {row.stale && <Badge tone="warning">{t('banquets.sheet.stale')}</Badge>}
        {row.has_draft && <Badge tone="info">{t('banquets.sheet.draftOpen')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">{[row.booking_number, period(row), row.spaces.join(', '), t('banquets.people', { count: row.guests })].filter(Boolean).join(' · ')}</p>
      {row.waiting.length > 0 && <p className="text-sm">{t('banquets.sheet.waiting', { teams: names(row.waiting) })}</p>}
    </li>
  )
}

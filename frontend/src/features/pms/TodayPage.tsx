import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { RegistrationCardButton } from './RegistrationCardButton'
import { CheckInPanel, CheckOutButton } from './StayPanels'

type DayLists = components['schemas']['DayLists']
type Row = components['schemas']['TodayRow']
const TABS = ['arrivals', 'departures', 'in_house', 'no_shows'] as const
type Tab = (typeof TABS)[number]

/** Listes du jour (7.6) : arrivées, départs, clients présents, non présentés. */
export function TodayPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const lists = useHereQuery<DayLists>('pms/today')
  const [tab, setTab] = useState<Tab>('arrivals')
  const [type, setType] = useState('')
  const [open, setOpen] = useState('')
  if (!establishmentId) {
    return <AdminPage title={t('menu.pms.today')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  const data = lists.data
  const rows = (data?.[tab] ?? []).filter((r) => !type || r.room_type_code === type)
  const types = [...new Set(TABS.flatMap((k) => data?.[k] ?? []).map((r) => r.room_type_code))].sort()
  return (
    <AdminPage title={t('menu.pms.today')} loading={lists.isPending} error={lists.error}>
      {data && <p>{t('stay.operatingDate', { date: data.date })}</p>}
      <div role="tablist" className="flex flex-wrap gap-2 print:hidden">
        {TABS.map((key) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key}
            className={`rounded border px-3 py-1 ${tab === key ? 'bg-neutral-900 text-white' : ''}`}
            onClick={() => setTab(key)}>
            {t(`stay.lists.${key}`)} ({data?.[key].length ?? 0})
          </button>
        ))}
      </div>
      <div className="flex items-end gap-2 print:hidden">
        <Select label={t('pms.type')} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">{t('common.all')}</option>
          {types.map((code) => <option key={code} value={code}>{code}</option>)}
        </Select>
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
      </div>
      {rows.length === 0 && <p>{t('stay.emptyList')}</p>}
      <ul className="divide-y">
        {rows.map((r) => (
          <li key={r.id} className="space-y-1 py-2">
            <RowLine row={r} />
            {tab === 'arrivals' && r.status === 'confirmee' && canHere('stay.check_in') && (
              open === r.id
                ? (
                  <div className="space-y-2">
                    <RegistrationCardButton reservationId={r.id} />
                    <CheckInPanel reservation={r} onDone={() => setOpen('')} />
                  </div>
                )
                : <Button className="print:hidden" onClick={() => setOpen(r.id)}>{t('stay.checkIn')}</Button>
            )}
            {tab === 'departures' && canHere('stay.check_out') && <CheckOutButton reservation={r} />}
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

function RowLine({ row: r }: { row: Row }) {
  const { t } = useTranslation()
  return (
    <p>
      <Link className="underline" to={`/reservations/${r.id}`}>{r.number}</Link>
      {' '}· {r.customer_name} · {r.room_type_code}
      {r.room_number ? ` · ${t('booking.room')} ${r.room_number}` : ` · ${t('booking.noRoom')}`}
      {r.room_cleanliness && ` (${t(`pms.cleanliness.${r.room_cleanliness}`)})`}
      <span className="block text-sm text-neutral-600">
        {t('booking.stay', { arrival: r.arrival, departure: r.departure, count: r.nights_count })}
        {r.status === 'option' && ` · ${t('booking.statuses.option')}`}
        {r.expected_arrival_time && ` · ${t('stay.expectedAt', { time: r.expected_arrival_time.slice(0, 5) })}`}
        {r.guest_requests && ` · ${r.guest_requests}`}
        {r.care_instructions.length > 0 && <strong> · {r.care_instructions.join(' ; ')}</strong>}
        {r.watchlist !== 'aucune' && <strong className="text-amber-700"> · {t(`watchlist.states.${r.watchlist}`)}</strong>}
        {r.pre_registered && <strong className="text-emerald-700"> · {t('preRegistration.statuses.recu')}</strong>}
        {r.balance !== null && r.balance !== undefined && ` · ${t('stay.balance', { value: `${r.balance} ${r.currency}` })}`}
      </span>
    </p>
  )
}

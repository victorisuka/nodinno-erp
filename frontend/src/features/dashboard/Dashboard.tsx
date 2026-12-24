import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Icon, type IconName } from '@/components/Icon'
import { Badge, CardTitle, ErrorMessage, LinkButton, Loading, Page } from '@/components/ui'
import { useActiveEstablishment } from '@/features/account/store'
import { useHereQuery, useOrganisation, useOrgQuery, type Setup } from '@/features/admin/api'
import type { Me } from '@/features/auth/api'
import { showDates } from '@/lib/dates'
import { useNotifications } from '@/features/settings/useNotifications'
import { amount } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import { Donut, TrendChart } from './charts'
import { longDay, shortDay } from './format'

type Schemas = components['schemas']
type DayLists = Schemas['DayLists']
type Board = Schemas['Board']
type Closure = Schemas['Closure']
type ClosureCheck = Schemas['ClosureCheck']
type Issue = Schemas['Issue']

/** E10 : accueil. Chaque carte n'apparaît que si la personne a le droit d'en lire la source. */
export function Dashboard({ me, organisationName }: { me: Me; organisationName: string }) {
  const { t } = useTranslation()
  const { establishmentId, establishments, canHere, menus } = useOrganisation()
  const place = establishments.find((e) => e.id === establishmentId)
  const routes = menus.flatMap((group) => group.items.map((item) => item.route))
  const booking = canHere('reservation.view') && routes.includes('/aujourdhui')
  const lists = useHereQuery<DayLists>('pms/today', booking)
  const hello = t('dashboard.hello', { name: me.first_name })

  return (
    <Page
      title={place?.name ?? organisationName}
      subtitle={lists.data ? `${hello} ${t('dashboard.operatingDay', { date: longDay(lists.data.date) })}` : hello}
      actions={booking && (
        <>
          <LinkButton to="/planning"><Icon name="calendar" className="size-4" />{t('dashboard.openPlanning')}</LinkButton>
          {canHere('reservation.create') && (
            <LinkButton to="/reservations/nouvelle" variant="primary"><Icon name="plus" className="size-4" />{t('booking.new')}</LinkButton>
          )}
        </>
      )}
    >
      <SetupSteps />
      {place ? <Activity lists={booking ? lists : null} routes={routes} /> : <Places />}
    </Page>
  )
}

/** Étapes de démarrage restantes (RG-ORG-02), pour qui voit l'organisation. */
function SetupSteps() {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const setup = useOrgQuery<Setup>('organisation/setup-status', can('organisation.view'))
  const left = setup.data?.steps.filter((step) => !step.done) ?? []
  if (left.length === 0) return null
  return (
    <section role="status" className="space-y-2 border-amber-300 bg-amber-50">
      <h2 className="font-semibold">{t('setup.title')}</h2>
      <ul className="list-disc pl-5">
        {left.map((step) => (
          <li key={step.code}>{t(`setup.${step.code}`)}</li>
        ))}
      </ul>
    </section>
  )
}

/** Sans établissement actif : le choix se fait ici, en grand. */
function Places() {
  const { t } = useTranslation()
  const { organisationId, establishments } = useOrganisation()
  const { chooseEstablishment } = useActiveEstablishment()
  if (establishments.length === 0) return null
  return (
    <section>
      <CardTitle>{t('dashboard.choosePlace')}</CardTitle>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {establishments.map((place) => (
          <li key={place.id}>
            <button type="button" onClick={() => chooseEstablishment(organisationId, place.id)}
              className="flex w-full items-center gap-3 rounded-lg border border-neutral-200 p-4 text-left hover:border-brand-400 hover:bg-brand-50">
              <span className="chamfer flex size-10 shrink-0 items-center justify-center bg-brand-100 text-brand-700 [--cut:0.6rem]"><Icon name="building" /></span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold text-neutral-900">{place.name}</span>
                <span className="block text-sm text-neutral-600">{t(`establishmentType.${place.type}`)}</span>
              </span>
              {place.status !== 'actif' && <Badge>{t(`establishmentStatus.${place.status}`)}</Badge>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Activity({ lists, routes }: { lists: { data?: DayLists; error: unknown; isPending: boolean } | null; routes: string[] }) {
  const { canHere } = useOrganisation()
  const seesReports = canHere('report.view') && routes.includes('/rapports')
  const closures = useHereQuery<Closure[]>('pms/closures', seesReports)
  const board = useHereQuery<Board>('pms/housekeeping/board', canHere('housekeeping.manage') && routes.includes('/menage'))
  const day = lists?.data
  const lastClosures = closures.data ?? []
  return (
    <>
      <ErrorMessage error={lists?.error ?? closures.error ?? board.error} />
      {lists?.isPending && <Loading />}
      {(day || lastClosures.length > 0) && <Tiles day={day} closures={lastClosures} />}
      <div className="grid gap-5 xl:grid-cols-12">
        {closures.data && <Trend closures={closures.data} />}
        {board.data && board.data.rooms.length > 0 && <Rooms board={board.data} />}
        {day && <Arrivals day={day} />}
        <Todo day={day} board={board.data} routes={routes} />
        <News />
      </div>
    </>
  )
}

/** Chiffres du jour, et ceux de la dernière journée clôturée comparée à la précédente. */
function Tiles({ day, closures }: { day?: DayLists; closures: Closure[] }) {
  const { t } = useTranslation()
  const [last, before] = closures
  const occupancy = last && Number(last.report.occupancy) * 100
  const points = last && before ? Math.round(occupancy - Number(before.report.occupancy) * 100) : null
  const previous = before ? Number(before.report.room_revenue) : 0
  const growth = last && previous > 0 && before.report.currency === last.report.currency
    ? Math.round((Number(last.report.room_revenue) / previous - 1) * 100) : null
  const versus = before && t('dashboard.versus', { day: shortDay(before.day) })
  return (
    <ul className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-6 2xl:grid-cols-5">
      {day && (
        <>
          <Tile icon="arrivals" label={t('dashboard.tiles.arrivals')} value={String(day.arrivals.length)} to="/aujourdhui"
            note={day.arrivals.length === 0 ? t('dashboard.noneExpected') : t('dashboard.unassigned', { count: day.arrivals.filter((r) => !r.room_id).length })} />
          <Tile icon="departures" label={t('dashboard.tiles.departures')} value={String(day.departures.length)} to="/aujourdhui"
            note={day.departures.length === 0 ? t('dashboard.nonePlanned') : t('dashboard.unsettled', { count: day.departures.filter((r) => Number(r.balance ?? 0) > 0).length })} />
          <Tile icon="user" label={t('dashboard.tiles.inHouse')} value={String(day.in_house.length)} to="/aujourdhui"
            note={t('dashboard.guests', { count: day.in_house.reduce((sum, r) => sum + r.adults + r.children_ages.length, 0) })} />
        </>
      )}
      {last && (
        <>
          <Tile icon="bed" label={t('dashboard.tiles.occupancy', { day: shortDay(last.day) })} value={`${Math.round(occupancy)} %`} to="/rapports"
            delta={points} unit={t('dashboard.points')} note={versus ?? t('dashboard.firstClosure')} />
          <Tile icon="coins" label={t('dashboard.tiles.revenue', { day: shortDay(last.day) })} value={amount(last.report.room_revenue, last.report.currency)} to="/rapports"
            delta={growth} unit="%" note={versus ?? t('dashboard.firstClosure')} />
        </>
      )}
    </ul>
  )
}

function Tile({ icon, label, value, note, delta, unit, to }: {
  icon: IconName; label: string; value: string; note: string; delta?: number | null; unit?: string; to: string
}) {
  return (
    <li className="card relative p-4 nth-5:col-span-2 lg:col-span-2 lg:nth-[n+4]:col-span-3 2xl:col-span-1 2xl:nth-[n+4]:col-span-1 hover:border-brand-300">
      <div className="flex items-start gap-3">
        <span className="chamfer hidden size-10 shrink-0 items-center justify-center bg-brand-50 text-brand-700 sm:flex [--cut:0.6rem]"><Icon name={icon} /></span>
        <div className="min-w-0">
          <p className="text-sm text-neutral-600"><Link to={to} className="after:absolute after:inset-0">{label}</Link></p>
          <p className="mt-0.5 whitespace-nowrap font-display text-2xl font-semibold tracking-tight text-neutral-900">{value}</p>
        </div>
      </div>
      <p className="mt-3 text-sm text-neutral-600">
        {delta !== null && delta !== undefined && (
          <strong className={cn('mr-1.5 font-semibold', delta > 0 ? 'text-emerald-700' : delta < 0 ? 'text-red-700' : 'text-neutral-700')}>
            {delta > 0 ? '+' : delta < 0 ? '−' : ''}{Math.abs(delta)} {unit}
          </strong>
        )}
        {note}
      </p>
    </li>
  )
}

const MEASURES = ['revenue', 'occupancy', 'revpar'] as const

function Trend({ closures }: { closures: Closure[] }) {
  const { t } = useTranslation()
  const [measure, setMeasure] = useState<(typeof MEASURES)[number]>('revenue')
  const [days, setDays] = useState(14)
  const kept = closures.slice(0, days).reverse()
  const currency = kept[0]?.report.currency ?? ''
  const money = (value: number, compact?: boolean) =>
    compact
      ? value.toLocaleString('fr-FR', { notation: 'compact', maximumFractionDigits: 1 })
      : amount(value, currency)
  const share = (value: number) => `${Math.round(value)} %`
  const read = (c: Closure) =>
    measure === 'occupancy' ? Number(c.report.occupancy) * 100
      : Number(measure === 'revenue' ? c.report.room_revenue : c.report.revpar)
  return (
    <section className="card xl:col-span-8">
      <CardTitle action={
        <select aria-label={t('dashboard.period')} value={days} onChange={(e) => setDays(Number(e.target.value))} className="control w-auto py-1.5 text-sm">
          {[7, 14, 30, 60].map((n) => <option key={n} value={n}>{t('dashboard.lastDays', { count: n })}</option>)}
        </select>
      }>{t('dashboard.trend')}</CardTitle>
      <div className="tabs mb-4">
        {MEASURES.map((key) => (
          <button key={key} type="button" className="tab" aria-pressed={measure === key} onClick={() => setMeasure(key)}>{t(`dashboard.measures.${key}`)}</button>
        ))}
      </div>
      {kept.length === 0
        ? <Empty>{t('dashboard.noClosure')}</Empty>
        : <TrendChart label={t(`dashboard.measures.${measure}`)} points={kept.map((c) => ({ day: c.day, value: read(c) }))}
            format={measure === 'occupancy' ? share : money} max={measure === 'occupancy' ? 100 : undefined} />}
    </section>
  )
}

/** Couleurs vérifiées pour le daltonisme (décision 0033) ; la légende porte les nombres. */
function Rooms({ board }: { board: Board }) {
  const { t } = useTranslation()
  const service = board.rooms.filter((r) => !r.out_of_service)
  const count = (state: string) => service.filter((r) => r.cleanliness === state).length
  return (
    <section className="card xl:col-span-4">
      <CardTitle action={<Link to="/menage" className="text-sm underline">{t('dashboard.seeHousekeeping')}</Link>}>{t('dashboard.rooms')}</CardTitle>
      <Donut total={board.rooms.length} caption={t('dashboard.roomCount', { count: board.rooms.length })} slices={[
        { key: 'inspectee', label: t('pms.cleanliness.inspectee'), value: count('inspectee'), color: '#0a7199' },
        { key: 'propre', label: t('pms.cleanliness.propre'), value: count('propre'), color: '#3cb1da' },
        { key: 'sale', label: t('pms.cleanliness.sale'), value: count('sale'), color: '#e0563f' },
        { key: 'hs', label: t('closure.outOfService'), value: board.rooms.length - service.length, color: '#8b9ca8' },
      ]} />
      <p className="mt-4 border-t border-neutral-200 pt-3 text-sm text-neutral-600">
        {t('dashboard.occupied', { count: board.rooms.filter((r) => r.occupied).length })}
      </p>
    </section>
  )
}

function Arrivals({ day }: { day: DayLists }) {
  const { t } = useTranslation()
  const rows = day.arrivals.slice(0, 6)
  return (
    <section className="card min-w-0 xl:col-span-8">
      <CardTitle action={<Link to="/aujourdhui" className="text-sm underline">{t('dashboard.seeDay')}</Link>}>{t('dashboard.arrivals')}</CardTitle>
      {rows.length === 0 ? <Empty>{t('dashboard.noArrival')}</Empty> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr><th>{t('booking.customer')}</th><th>{t('booking.reservation')}</th><th>{t('booking.room')}</th><th>{t('dashboard.departure')}</th><th>{t('booking.status')}</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-neutral-200">
                  <td className="font-medium text-neutral-900">{r.customer_name}</td>
                  <td><Link className="whitespace-nowrap underline" to={`/reservations/${r.id}`}>{r.number}</Link></td>
                  <td className="whitespace-nowrap">{r.room_number ?? t('booking.noRoom')} <span className="text-neutral-500">{r.room_type_code}</span></td>
                  <td className="whitespace-nowrap">{shortDay(r.departure)}</td>
                  <td><Badge tone={r.status === 'option' ? 'warning' : 'info'}>{t(`booking.statuses.${r.status}`)}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** Ce qui attend une décision, le plus pressé d'abord. */
function Todo({ day, board, routes }: { day?: DayLists; board?: Board; routes: string[] }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const has = (route: string, permission: string) => canHere(permission) && routes.includes(route)
  const check = useHereQuery<ClosureCheck>('pms/closure/check', has('/cloture', 'closure.run'))
  const issues = useHereQuery<Issue[]>('pms/issues?status=ouvert', has('/signalements', 'room_issue.report'))
  const overdue = useHereQuery<{ count: number }>('socle/invoices?overdue=1', has('/factures', 'invoice.view'))
  const late = check.data && check.data.clock_day > check.data.day
  const items: [string, IconName, number, string][] = [
    ['closureLate', 'moon', late ? 1 : 0, '/cloture'],
    ['noShows', 'alert', day?.no_shows.length ?? 0, '/aujourdhui'],
    ['dirtyArrivals', 'sparkle', board?.rooms.filter((r) => r.arrival_today && r.cleanliness === 'sale').length ?? 0, '/menage'],
    ['preRegistered', 'checklist', day?.arrivals.filter((r) => r.pre_registered).length ?? 0, '/aujourdhui'],
    ['issues', 'wrench', issues.data?.length ?? 0, '/signalements'],
    ['overdue', 'invoice', overdue.data?.count ?? 0, routes.includes('/relances') ? '/relances' : '/factures'],
  ]
  const left = items.filter(([, , count]) => count > 0)
  return (
    <section className="card xl:col-span-4">
      <CardTitle>{t('dashboard.todo')}</CardTitle>
      <ErrorMessage error={check.error ?? issues.error ?? overdue.error} />
      {left.length === 0 ? <Empty>{t('dashboard.nothing')}</Empty> : (
        <ul className="-mx-2 space-y-0.5">
          {left.map(([key, icon, count, to]) => (
            <li key={key}>
              <Link to={to} className="flex items-center gap-3 rounded px-2 py-2 text-sm text-neutral-800 hover:bg-neutral-100">
                <Icon name={icon} className="text-neutral-500" />
                <span className="flex-1">{t(`dashboard.items.${key}`, { count, day: check.data ? shortDay(check.data.day) : '' })}</span>
                <Icon name="chevron" className="size-4 text-neutral-400" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function News() {
  const { t } = useTranslation()
  const page = useNotifications()
  const notes = page.data?.results.slice(0, 5) ?? []
  if (notes.length === 0) return null
  return (
    <section className="card xl:col-span-12">
      <CardTitle action={<Link to="/notifications" className="text-sm underline">{t('dashboard.seeAll')}</Link>}>{t('dashboard.news')}</CardTitle>
      <ul className="divide-y divide-neutral-200">
        {notes.map((note) => (
          <li key={note.id} className="flex flex-wrap items-baseline justify-between gap-x-4 py-2 text-sm">
            <span className={note.read_at ? 'text-neutral-600' : 'font-medium text-neutral-900'}>
              {showDates(t(`notifications.kinds.${note.kind}`, note.params as Record<string, string>))}
            </span>
            <span className="text-neutral-500">{new Date(note.created_at).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

const Empty = ({ children }: { children: ReactNode }) => <p className="py-6 text-center text-sm text-neutral-600">{children}</p>

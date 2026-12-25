import { useEffect, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, LinkButton } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { ORDER_TONES, duration, moment, type Order } from '../model'
import { OrderParts } from '../OrderParts'
import { Finish, Pause } from '../OrderPage'
import { PlaceBadges, RoomWarning } from '../RoomBlock'
import { Picture, PriorityBadge } from '../shared'
import { useFlush, useMyWork, useNow, useWhere } from './hooks'
import { keptPhoto } from './photos'
import { abandon, act, retry, takePhoto } from './sender'
import { GROUPS, groupOf, type Gesture } from './store'

/** E182 : la journée du technicien, du plus pressé au moins pressé. Elle s'ouvre aussi sans réseau. */
export function MyOrdersPage() {
  const { t } = useTranslation()
  const { copy, orders, error, isError, isPending } = useMyWork()
  const { canHere } = useOrganisation()
  const groups = copy ? GROUPS.map((name) => ({ name, rows: orders.filter((o) => groupOf(o, copy.today) === name) })).filter((g) => g.rows.length > 0) : []
  return (
    <AdminPage title={t('menu.maintenance.mine')} loading={!copy && isPending} error={copy ? null : error}
      actions={canHere('maintenance_request.create') && <LinkButton to="/signaler-une-panne">{t('maintenance.reportIt')}</LinkButton>}>
      {copy && isError && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.field.copyOf', { at: moment(copy.saved_at) })}</p>}
      {groups.length === 0 && <p>{t('maintenance.field.nothing')}</p>}
      {groups.map(({ name, rows }) => (
        <section key={name}>
          <CardTitle>{t(`maintenance.field.groups.${name}`)}</CardTitle>
          <ul className="space-y-2">{rows.map((row) => <Card key={row.id} row={row} />)}</ul>
        </section>
      ))}
    </AdminPage>
  )
}

function Card({ row }: { row: Order }) {
  const { t } = useTranslation()
  const { gestures } = useMyWork()
  const own = gestures.filter((g) => g.order_id === row.id)
  return (
    <li>
      <Link to={`/mes-ordres/${row.id}`} className="block min-h-11 space-y-1 rounded border border-neutral-200 p-3 hover:border-brand-600">
        <span className="block font-semibold">{row.title}</span>
        <span className="block text-sm text-neutral-600">{[row.location, row.equipment?.name].filter(Boolean).join(' · ')}</span>
        <span className="flex flex-wrap items-center gap-2">
          {row.working ? <Badge tone="info">{t('maintenance.field.working')}</Badge> : <Badge tone={ORDER_TONES[row.status]}>{t(`maintenance.orderStatuses.${row.status}`)}</Badge>}
          {row.priority !== 'normale' && <PriorityBadge priority={row.priority} />}
          <PlaceBadges row={row} />
          {row.late && <Badge tone="critical">{t('maintenance.late')}</Badge>}
          {own.some((g) => g.refused) ? <Badge tone="critical">{t('maintenance.field.refused')}</Badge> : own.length > 0 && <Badge tone="warning">{t('maintenance.field.toSend')}</Badge>}
          <span className="text-sm">{row.status === 'en_attente' && row.resume_on ? t('maintenance.resumeOn', { date: showDates(row.resume_on) }) : row.planned_on && row.status === 'planifie' && showDates(row.planned_on)}</span>
        </span>
      </Link>
    </li>
  )
}

/** Un ordre, au téléphone : un geste principal en bas de l'écran, qui change avec l'état. */
export function MyOrderPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { copy, orders, gestures, error, isPending } = useMyWork()
  const order = orders.find((o) => o.id === id)
  const own = gestures.filter((g) => g.order_id === id)
  const other = orders.find((o) => o.working && o.id !== id)
  return (
    <AdminPage title={order?.title ?? t('menu.maintenance.mine')} subtitle={order?.number} back="/mes-ordres" loading={!copy && isPending} error={copy ? null : error}>
      {order ? <Sheet key={order.id} order={order} own={own} other={other} /> : <p>{t('maintenance.field.gone')}</p>}
      {/* L'ordre a pu quitter la liste avant que ses gestes ne partent : la saisie reste visible. */}
      {!order && own.some((g) => g.refused) && <Refusal order={id!} own={own} />}
    </AdminPage>
  )
}

function Sheet({ order, own, other }: { order: Order; own: Gesture[]; other?: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const flush = useFlush()
  const [panel, setPanel] = useState<'' | 'pause' | 'finish'>('')
  const [error, setError] = useState<unknown>(null)
  const move = (gesture: Parameters<typeof act>[0]) => {
    try {
      act(gesture)
      setError(null)
      setPanel('')
      void flush()
    } catch (failure) {
      setError(failure)
    }
  }
  const refused = own.some((g) => g.refused)
  const running = order.status === 'en_cours'
  const over = ['termine', 'cloture', 'annule'].includes(order.status)
  const free = !refused && !over
  const canStart = free && !order.working
  const canCheck = free && !!order.started_at
  return (
    <>
      {refused && <Refusal order={order.id} own={own} />}
      <section className="space-y-3">
        <p className="flex flex-wrap gap-2">
          <Badge tone={ORDER_TONES[order.status]}>{t(`maintenance.orderStatuses.${order.status}`)}</Badge>
          <PriorityBadge priority={order.priority} />
          <PlaceBadges row={order} />
        </p>
        <p className="text-lg"><strong>{order.location}</strong>{order.equipment && ` · ${order.equipment.name} (${order.equipment.code})`}</p>
        {!over && <RoomWarning row={order} />}
        {order.safety && !over && <div role="note" className="rounded border border-red-200 bg-red-50 p-3"><p className="font-semibold">{t('maintenance.safety')}</p><p className="whitespace-pre-line">{order.safety}</p></div>}
        {order.return_reason && running && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.returnedBecause', { reason: order.return_reason })}</p>}
        {order.warranty_until && !over && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.warrantyWarning', { date: showDates(order.warranty_until) })} {order.warranty_contact}</p>}
        {order.description && order.description !== order.title && <p className="whitespace-pre-line">{order.description}</p>}
        {order.status === 'en_attente' && order.wait_reason && <p>{[t(`maintenance.waits.${order.wait_reason}`), order.wait_note, order.resume_on && t('maintenance.resumeOn', { date: showDates(order.resume_on) })].filter(Boolean).join(' · ')}</p>}
        {order.solution && over && <p><strong>{t('maintenance.solution')}</strong> {order.solution}</p>}
        <Spent order={order} />
        {own.length > 0 && !refused && <p role="status" className="text-sm text-amber-900">{t('maintenance.field.kept', { count: own.length })}</p>}
      </section>
      {order.tasks.length > 0 && (
        <section>
          <CardTitle>{t('maintenance.checklistTitle')}</CardTitle>
          {free && !order.started_at && <p className="text-sm text-neutral-600">{t('maintenance.field.startFirst')}</p>}
          <ul className="space-y-1">
            {order.tasks.map((task) => (
              <li key={task.id} className="flex items-center justify-between gap-2">
                <label className="flex min-h-11 items-center gap-3">
                  <input type="checkbox" className="size-6" checked={task.state === 'faite'} disabled={!canCheck} onChange={(e) => move({ order_id: order.id, kind: 'point', task_id: task.id, state: e.target.checked ? 'faite' : 'a_faire' })} />
                  <span className={task.state === 'sans_objet' ? 'text-neutral-500 line-through' : undefined}>{task.label} {task.needs_photo && <Badge tone="info">{t('maintenance.photoNeeded')}</Badge>}</span>
                </label>
                {canCheck && task.state !== 'faite' && <Button className="min-h-11" aria-label={t(task.state === 'sans_objet' ? 'maintenance.unskipNamed' : 'maintenance.skipNamed', { name: task.label })} onClick={() => move({ order_id: order.id, kind: 'point', task_id: task.id, state: task.state === 'sans_objet' ? 'a_faire' : 'sans_objet' })}>{t(task.state === 'sans_objet' ? 'maintenance.unskip' : 'maintenance.skip')}</Button>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {/* Une pièce sort du stock tout de suite : il faut le réseau, et que le début du travail soit parti. */}
      {own.length === 0 ? <OrderParts order={order} works={!refused} /> : free && <p className="text-sm text-neutral-600">{t('maintenance.parts.needsNetwork')}</p>}
      <section className="space-y-3">
        <CardTitle>{t('maintenance.photos')}</CardTitle>
        <Photos order={order} own={own} />
        {!refused && order.status !== 'cloture' && order.status !== 'annule' && (
          <>
            <p className="text-sm text-neutral-600">{t('maintenance.photoPrivacy')}</p>
            <div className="flex flex-wrap gap-2">
              <Camera order={order.id} moment="avant" />
              <Camera order={order.id} moment="apres" />
            </div>
          </>
        )}
      </section>
      {canHere('work_order.view') && <p><Link className="underline" to={`/ordres-de-travail/${order.id}`}>{t('maintenance.field.fullSheet')}</Link></p>}
      <ErrorMessage error={error} />
      {panel === 'finish' && free && (
        <section ref={reveal} className="space-y-3">
          <Camera order={order.id} moment="apres" />
          <Finish order={order} pending={false} photoKept={own.some((g) => g.kind === 'photo')} onSubmit={(finish) => move({ order_id: order.id, kind: 'terminer', finish })} />
        </section>
      )}
      {panel === 'pause' && free && <section ref={reveal}><Pause pending={false} onSubmit={(pause) => move({ order_id: order.id, kind: 'suspendre', pause })} /></section>}
      {free && (
        <div className="sticky bottom-0 z-10 -mx-4 flex gap-2 border-t border-neutral-200 bg-white p-3">
          {canStart && other && <p className="flex-1">{t('maintenance.field.busy')} <Link className="font-semibold underline" to={`/mes-ordres/${other.id}`}>{other.title}</Link></p>}
          {canStart && !other && <Button className="min-h-14 flex-1 text-lg" variant="primary" onClick={() => move({ order_id: order.id, kind: 'commencer' })}>{t(running ? 'maintenance.joinWork' : order.started_at ? 'maintenance.resume' : 'maintenance.start')}</Button>}
          {order.working && panel === '' && <Button className="min-h-14 flex-1 text-lg" variant="primary" onClick={() => setPanel('finish')}>{t('maintenance.finish')}</Button>}
          {order.working && panel === '' && <Button className="min-h-14" onClick={() => setPanel('pause')}>{t('maintenance.pause')}</Button>}
          {panel !== '' && <Button className="min-h-14 flex-1" onClick={() => setPanel('')}>{t('common.back')}</Button>}
        </div>
      )}
    </>
  )
}

/** Un panneau ouvert depuis le bas de l'écran se montre aussitôt. */
const reveal = (panel: HTMLElement | null) => panel?.scrollIntoView?.({ block: 'center' })

function Spent({ order }: { order: Order }) {
  const { t } = useTranslation()
  const now = useNow()
  const where = useWhere()
  const since = order.working ? order.times.find((x) => !x.ended_at && x.user_id === where?.userId)?.started_at : undefined
  const minutes = order.minutes + (since ? Math.max(0, Math.round((now - Date.parse(since)) / 60_000)) : 0)
  if (!since && !minutes) return null
  return <p>{since && <strong>{t('maintenance.timeRuns')} </strong>}{t('maintenance.timeSpent', { total: duration(minutes) })}</p>
}

/** Le bouton ouvre l'appareil photo du téléphone, ou ses images. */
function Camera({ order, moment: when }: { order: string; moment: 'avant' | 'apres' }) {
  const { t } = useTranslation()
  const id = useId()
  const flush = useFlush()
  const [error, setError] = useState(false)
  return (
    <div>
      <label htmlFor={id} className="inline-flex min-h-11 cursor-pointer items-center rounded border border-neutral-300 bg-white px-4 font-semibold focus-within:ring-2 focus-within:ring-brand-600 hover:border-brand-600">{t(when === 'avant' ? 'maintenance.photoBefore' : 'maintenance.photoAfter')}</label>
      <input id={id} type="file" accept="image/jpeg,image/png" className="sr-only" onChange={(e) => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (file) takePhoto(order, when, file).then(() => { setError(false); void flush() }, () => setError(true))
      }} />
      {error && <p role="alert" className="text-sm text-red-800">{t('maintenance.field.photoNotKept')}</p>}
    </div>
  )
}

function Photos({ order, own }: { order: Order; own: Gesture[] }) {
  const { t } = useTranslation()
  const later = t('maintenance.field.photoLater')
  return (
    <div className="flex flex-wrap gap-4">
      {order.requests.flatMap((r) => r.photos.map((p) => <Shot key={p} label={r.number}><Picture path={`maintenance/photos/${p}`} alt={t('maintenance.photoOf', { name: r.number })} missing={later} /></Shot>))}
      {order.photos.map((p) => <Shot key={p.id} label={t(`maintenance.moments.${p.moment}`)}><Picture path={`maintenance/photos/${p.id}`} alt={t(`maintenance.moments.${p.moment}`)} missing={later} /></Shot>)}
      {own.map((g) => g.kind === 'photo' && <Shot key={g.id} label={`${t(`maintenance.moments.${g.moment}`)} · ${t('maintenance.field.toSend')}`}><KeptPicture id={g.id} alt={t(`maintenance.moments.${g.moment}`)} /></Shot>)}
    </div>
  )
}
const Shot = ({ label, children }: { label: string; children: React.ReactNode }) => <figure className="space-y-1">{children}<figcaption className="text-sm">{label}</figcaption></figure>

function KeptPicture({ id, alt }: { id: string; alt: string }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    let made = ''
    let alive = true
    keptPhoto(id).then((photo) => {
      if (!photo || !alive) return
      made = URL.createObjectURL(photo)
      setUrl(made)
    }, () => undefined)
    return () => { alive = false; if (made) URL.revokeObjectURL(made) }
  }, [id])
  return url ? <img src={url} alt={alt} className="max-h-56 rounded border border-neutral-200 object-cover" /> : null
}

/** Le serveur a refusé : la saisie reste lisible, la personne renvoie ou renonce. */
function Refusal({ order, own }: { order: string; own: Gesture[] }) {
  const { t } = useTranslation()
  const flush = useFlush()
  return (
    <section role="alert" className="space-y-3 rounded border border-red-300 bg-red-50 p-4">
      <p className="font-semibold">{t('maintenance.field.refusedTitle')}</p>
      <p>{own.find((g) => g.refused)?.refused}</p>
      <ul className="space-y-1 text-sm">
        {own.map((g) => (
          <li key={g.id}>
            {moment(g.at)} · {t(`maintenance.field.did.${g.kind}`)}
            {g.kind === 'terminer' && <span className="block whitespace-pre-line">{[g.finish?.cause, g.finish?.solution].filter(Boolean).join('\n')}</span>}
            {g.kind === 'suspendre' && g.pause?.note && ` · ${g.pause.note}`}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Button className="min-h-11" onClick={() => { retry(order); void flush() }}>{t('maintenance.field.retry')}</Button>
        <Button className="min-h-11" onClick={() => { if (window.confirm(t('maintenance.field.abandonConfirm'))) abandon(order) }}>{t('maintenance.field.abandon')}</Button>
      </div>
    </section>
  )
}

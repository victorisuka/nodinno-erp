import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ConfirmationPanel } from './ConfirmationPanel'
import { OverLimit } from './OverLimit'
import { CustomerChooser, type Chosen } from './ReservationsPages'

type Schemas = components['schemas']
type GroupRow = Schemas['ReservationGroupRow']
type Group = Schemas['ReservationGroup']
type Row = Schemas['ReservationRow']
type Plan = Schemas['RatePlan']
type RoomType = Schemas['RoomType']
type Source = Schemas['Source']
type Result = Schemas['BatchResult']
type Entry = Schemas['Waitlist']
type Reservation = Schemas['Reservation']

const BILLINGS = ['responsable', 'occupant', 'mixte']
const OPEN = ['option', 'confirmee']
const newKey = () => crypto.randomUUID()

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

function useCatalogue() {
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const sources = useHereQuery<Source[]>('pms/sources')
  return {
    types: types.data?.filter((x) => x.status === 'actif') ?? [],
    plans: plans.data?.filter((x) => x.status === 'actif') ?? [],
    sources: sources.data?.filter((x) => x.active !== false) ?? [],
  }
}

/** E69 Groupes. */
export function GroupsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [q, setQ] = useState('')
  const list = useHereQuery<GroupRow[]>(`pms/groups?q=${encodeURIComponent(q)}`)
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.groups')} />
  return (
    <AdminPage title={t('menu.pms.groups')} loading={list.isPending} error={list.error}>
      {canHere('reservation.create') && <Link className="underline" to="/groupes/nouveau">{t('groups.new')}</Link>}
      <Field label={t('groups.find')} value={q} onChange={(e) => setQ(e.target.value)} />
      {list.data?.length === 0 && <p>{t('groups.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((g) => (
          <li key={g.id} className="py-2">
            <Link className="underline" to={`/groupes/${g.id}`}>{g.number} · {g.name}</Link>
            <span className="block text-sm text-neutral-600">
              {g.leader_name} · {t('groups.rooms', { count: g.rooms })} · {g.arrival} → {g.departure}
            </span>
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

type Line = { key: string; room_type_id: string; plan_id: string; rooms: string; adults: string }
const newLine = (rooms = '1'): Line => ({ key: newKey(), room_type_id: '', plan_id: '', rooms, adults: '2' })

function lineBodies(lines: Line[], types: RoomType[], plans: Plan[]) {
  return lines.map((l) => ({
    room_type_id: l.room_type_id || types[0]?.id, plan_id: l.plan_id || plans[0]?.id,
    rooms: Number(l.rooms), adults: Number(l.adults),
  }))
}

/** Lignes « tant de chambres de ce type, à ce plan », à la création comme à l'ajout. */
function LinesEditor({ lines, setLines, types, plans }: {
  lines: Line[]; setLines: (lines: Line[]) => void; types: RoomType[]; plans: Plan[]
}) {
  const { t } = useTranslation()
  const change = (line: Line, patch: Partial<Line>) => setLines(lines.map((l) => (l.key === line.key ? { ...l, ...patch } : l)))
  return (
    <>
      {lines.map((line) => (
        <fieldset key={line.key} className="grid grid-cols-2 gap-2 rounded border border-neutral-300 p-2">
          <Select label={t('pms.type')} value={line.room_type_id || types[0]?.id} onChange={(e) => change(line, { room_type_id: e.target.value })}>
            {types.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}
          </Select>
          <Select label={t('tariffs.plan')} value={line.plan_id || plans[0]?.id} onChange={(e) => change(line, { plan_id: e.target.value })}>
            {plans.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}
          </Select>
          <Field label={t('groups.roomCount')} type="number" min="1" max="100" required value={line.rooms} onChange={(e) => change(line, { rooms: e.target.value })} />
          <Field label={t('groups.adultsPerRoom')} type="number" min="1" required value={line.adults} onChange={(e) => change(line, { adults: e.target.value })} />
          {lines.length > 1 && (
            <button type="button" className="text-left underline" onClick={() => setLines(lines.filter((l) => l.key !== line.key))}>{t('groups.removeLine')}</button>
          )}
        </fieldset>
      ))}
      <button type="button" className="underline" onClick={() => setLines([...lines, newLine()])}>
        {t('groups.addLine')}
      </button>
    </>
  )
}

/** Création d'un bloc : toutes les chambres sont réservées, ou aucune (6.8). */
export function NewGroupPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId, canHere } = useOrganisation()
  const { types, plans, sources } = useCatalogue()
  const [leader, setLeader] = useState<Chosen>(null)
  const [agent, setAgent] = useState<Chosen>(null)
  const [sourceId, setSourceId] = useState('')
  const [lines, setLines] = useState<Line[]>(() => [newLine('2')])
  const [key] = useState(newKey)
  const source = sources.find((s) => s.id === sourceId)
  const create = useOrgMutation<Group, Record<string, string>>((v) => ({
    path: 'pms/groups',
    here: true,
    headers: { 'Idempotency-Key': key },
    body: {
      name: v.name, leader_id: leader?.id, billing: v.billing, source_id: sourceId, agent_id: agent?.id ?? null,
      external_reference: v.external_reference ?? '', arrival: v.arrival, departure: v.departure, notes: v.notes ?? '',
      lines: lineBodies(lines, types, plans),
      override_reason: v.credit_reason || (v.override_reason ?? ''),
      accept_over_limit: !!v.credit_reason,
    },
  }), (group) => navigate(`/groupes/${group.id}`))
  if (!establishmentId) return <NeedEstablishment title={t('groups.new')} />
  return (
    <AdminPage title={t('groups.new')} back="/groupes">
      <CustomerChooser label={t('groups.leader')} chosen={leader} onChoose={setLeader} />
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('groups.create')}>
        <Field name="name" label={t('groups.name')} required maxLength={150} />
        <div className="grid grid-cols-2 gap-3">
          <Field name="arrival" type="date" label={t('quote.arrival')} required />
          <Field name="departure" type="date" label={t('quote.departure')} required />
        </div>
        <LinesEditor lines={lines} setLines={setLines} types={types} plans={plans} />
        <Select name="billing" label={t('groups.billing')}>
          {BILLINGS.map((b) => <option key={b} value={b}>{t(`groups.billings.${b}`)}</option>)}
        </Select>
        <Select label={t('booking.source')} value={sourceId} onChange={(e) => { setSourceId(e.target.value); setAgent(null) }} required>
          <option value="">{t('booking.chooseSource')}</option>
          {sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
        {(source?.category === 'agence' || source?.category === 'societe') && (
          <CustomerChooser label={t('booking.agent')} chosen={agent} onChoose={setAgent} />
        )}
        {source?.category === 'plateforme' && <Field name="external_reference" label={t('booking.externalReference')} required />}
        <Field name="notes" label={t('booking.notes')} />
        {canHere('reservation.override') && <Field name="override_reason" label={t('booking.overrideReason')} />}
      </Form>
      <OverLimit error={create.error} onAccept={(reason) => create.mutate({ ...create.variables, credit_reason: reason } as Record<string, string>)} />
    </AdminPage>
  )
}

/** « Prénom Nom » ou « Prénom;Nom » par ligne : liste collée ou lue dans un fichier. */
function parseNames(text: string) {
  return text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).map((line) => {
    const cells = line.split(/[;,\t]/).map((c) => c.trim().replace(/^"|"$/g, ''))
    if (cells.length > 1) return { first_name: cells[0], last_name: cells[1] }
    const cut = line.indexOf(' ')
    return cut < 0 ? { first_name: '', last_name: line } : { first_name: line.slice(0, cut), last_name: line.slice(cut + 1) }
  })
}

/** Chambres ajoutées après coup : toutes réservées, ou aucune ; source et facturation du groupe. */
function AddRooms({ group: g, onDone }: { group: Group; onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const { types, plans } = useCatalogue()
  const [lines, setLines] = useState<Line[]>(() => [newLine()])
  const [key] = useState(newKey)
  const add = useOrgMutation<Group, Record<string, string>>((v) => ({
    path: `pms/groups/${g.id}/rooms`, here: true, headers: { 'Idempotency-Key': key },
    body: {
      arrival: v.arrival, departure: v.departure, lines: lineBodies(lines, types, plans),
      override_reason: v.credit_reason || (v.override_reason ?? ''), accept_over_limit: !!v.credit_reason,
    },
  }), onDone)
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <h2 className="font-medium">{t('groups.addRooms')}</h2>
      <p className="text-sm">{t('groups.addRoomsHelp')}</p>
      <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('groups.create')}>
        <div className="grid grid-cols-2 gap-3">
          <Field name="arrival" type="date" label={t('quote.arrival')} required defaultValue={g.arrival ?? ''} />
          <Field name="departure" type="date" label={t('quote.departure')} required defaultValue={g.departure ?? ''} />
        </div>
        <LinesEditor lines={lines} setLines={setLines} types={types} plans={plans} />
        {canHere('reservation.override') && <Field name="override_reason" label={t('booking.overrideReason')} />}
      </Form>
      <OverLimit error={add.error} onAccept={(reason) => add.mutate({ ...add.variables, credit_reason: reason } as Record<string, string>)} />
    </section>
  )
}

/** Une réservation déjà faite rejoint le groupe : son prix et son occupant restent (0043). */
function AttachReservation({ group: g }: { group: Group }) {
  const { t } = useTranslation()
  const [q, setQ] = useState('')
  const found = useHereQuery<{ results: Row[] }>(`pms/reservations?status=${OPEN.join(',')}&ungrouped=true&q=${encodeURIComponent(q)}`)
  const attach = useOrgMutation<Group, { id: string; reason?: string }>(({ id, reason }) => ({
    path: `pms/groups/${g.id}/attach`, here: true,
    body: { reservation_id: id, override_reason: reason ?? '', accept_over_limit: !!reason },
  }))
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <h2 className="font-medium">{t('groups.attach')}</h2>
      <p className="text-sm">{t('groups.attachHelp')} {t(`groups.attachBilling.${g.billing}`)}</p>
      <Field label={t('groups.attachFind')} value={q} onChange={(e) => setQ(e.target.value)} />
      <ErrorMessage error={found.error ?? attach.error} />
      <OverLimit error={attach.error} onAccept={(reason) => attach.variables && attach.mutate({ id: attach.variables.id, reason })} />
      {found.data?.results.length === 0 && <p className="text-sm">{t('groups.attachNone')}</p>}
      <ul className="divide-y text-sm">
        {found.data?.results.slice(0, 10).map((r) => (
          <li key={r.id} className="flex flex-wrap items-center gap-2 py-1">
            <span>{r.number} · {r.customer_name} · {r.room_type_code} · {showDates(r.arrival)} → {showDates(r.departure)} · {amount(r.total, r.currency)}</span>
            <button type="button" className="underline" disabled={attach.isPending} aria-label={t('groups.attachOne', { number: r.number })}
              onClick={() => attach.mutate({ id: r.id })}>{t('groups.attachNow')}</button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Fiche d'un groupe : occupants, arrivée par lot, annulation partielle. */
export function GroupPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const group = useHereQuery<Group>(`pms/groups/${id}`)
  const [chosen, setChosen] = useState<string[]>([])
  const [names, setNames] = useState('')
  const [results, setResults] = useState<Result[]>([])
  const [adding, setAdding] = useState(false)
  const [attaching, setAttaching] = useState(false)
  const rooming = useOrgMutation<Group, Schemas['RoomingInput']>((body) => ({ path: `pms/groups/${id}/rooming`, here: true, body }), () => setNames(''))
  const cancel = useOrgMutation<Group, string>((reason) => ({
    path: `pms/groups/${id}/cancel-rooms`, here: true, body: { reservation_ids: chosen, reason },
  }), () => setChosen([]))
  const detach = useOrgMutation<Group, string>((reason) => ({
    path: `pms/groups/${id}/detach`, here: true,
    body: { reservation_ids: chosen, override_reason: reason, accept_over_limit: !!reason },
  }), () => setChosen([]))
  const arrive = useOrgMutation<Result[], string>((creditReason) => ({
    path: `pms/groups/${id}/check-in`, here: true,
    body: {
      items: chosen.map((x) => ({ reservation_id: x })), accept_over_limit: !!creditReason, credit_reason: creditReason,
    },
  }), (rows) => { setResults(rows); setChosen(rows.filter((r) => !r.done).map((r) => r.reservation_id)) })
  const g = group.data
  const open = g?.reservations.filter((r) => OPEN.includes(r.status)) ?? []
  const running = g?.reservations.some((r) => OPEN.includes(r.status) || r.status === 'arrivee') ?? false
  const parsed = parseNames(names)
  const toggle = (row: Row) => setChosen(chosen.includes(row.id) ? chosen.filter((x) => x !== row.id) : [...chosen, row.id])
  return (
    <AdminPage title={g ? `${g.number} · ${g.name}` : t('menu.pms.groups')} back="/groupes" loading={group.isPending} error={group.error}>
      {g && (
        <>
          <p>
            {t('groups.leader')} : <Link className="underline" to={`/clients/${g.leader_id}`}>{g.leader_name}</Link>
            {' '}· {t(`groups.billings.${g.billing}`)}
          </p>
          <p>{t('groups.rooms', { count: g.rooms })} · {g.arrival} → {g.departure} · {amount(g.total, g.currency)}</p>
          {g.release_on && <p>{t('groups.releaseOn', { date: showDates(g.release_on) })}</p>}
          {g.notes && <p className="text-sm">{g.notes}</p>}
          <ul className="divide-y">
            {g.reservations.map((r) => (
              <li key={r.id} className="flex gap-2 py-1">
                {OPEN.includes(r.status) && (
                  <input type="checkbox" aria-label={r.number} checked={chosen.includes(r.id)} onChange={() => toggle(r)} />
                )}
                <span>
                  <Link className="underline" to={`/reservations/${r.id}`}>{r.number}</Link> · {r.awaiting_name ? t('groups.awaitingName') : r.customer_name} · {r.room_type_code}
                  {r.room_number && ` (${r.room_number})`} · {t(`booking.statuses.${r.status}`)}
                </span>
              </li>
            ))}
          </ul>
          {open.length > 0 && (
            <button type="button" className="underline" onClick={() => setChosen(chosen.length === open.length ? [] : open.map((r) => r.id))}>
              {t('groups.selectAll')}
            </button>
          )}
          <div className="flex flex-wrap gap-2">
            {canHere('stay.check_in') && (
              <Button variant="primary" disabled={!chosen.length || arrive.isPending} onClick={() => arrive.mutate('')}>{t('groups.checkIn', { count: chosen.length })}</Button>
            )}
            {canHere('reservation.cancel') && (
              <Button disabled={!chosen.length || cancel.isPending} onClick={() => {
                const reason = window.prompt(t('groups.cancelReason'))
                if (reason?.trim()) cancel.mutate(reason)
              }}>{t('groups.cancelRooms', { count: chosen.length })}</Button>
            )}
            {canHere('reservation.edit') && (
              <Button disabled={!chosen.length || detach.isPending} onClick={() => {
                if (window.confirm(t('groups.detachConfirm'))) detach.mutate('')
              }}>{t('groups.detach', { count: chosen.length })}</Button>
            )}
            {running && canHere('reservation.edit') && (
              <Button aria-expanded={attaching} onClick={() => setAttaching(!attaching)}>{t('groups.attach')}</Button>
            )}
            {running && canHere('reservation.create') && (
              <Button aria-expanded={adding} onClick={() => setAdding(!adding)}>{t('groups.addRooms')}</Button>
            )}
          </div>
          <ErrorMessage error={arrive.error ?? cancel.error ?? detach.error} />
          <OverLimit error={detach.error} onAccept={detach.mutate} />
          {attaching && <AttachReservation group={g} />}
          {adding && <AddRooms group={g} onDone={() => setAdding(false)} />}
          {results.length > 0 && (
            <ul role="status" className="space-y-1 text-sm">
              {results.map((r) => (
                <li key={r.reservation_id} className={r.done ? 'text-emerald-700' : 'text-red-700'}>
                  {r.number} : {r.done ? t('groups.arrived', { room: r.room }) : r.message}
                </li>
              ))}
            </ul>
          )}
          {results.some((r) => r.code === 'PLAFOND_DEPASSE') && canHere('credit.override') && (
            <Button onClick={() => {
              const reason = window.prompt(t('credit.reason'))
              if (reason?.trim()) arrive.mutate(reason)
            }}>{t('credit.accept')}</Button>
          )}
          <ConfirmationPanel target="groups" id={g.id} confirmed={g.reservations.some((r) => r.status === 'confirmee')} />
          {canHere('reservation.edit') && open.length > 0 && (
            <section className="space-y-2">
              <h2 className="font-medium">{t('groups.rooming')}</h2>
              <p className="text-sm">{t('groups.roomingHelp')}</p>
              <label className="block text-sm">
                {t('groups.names')}
                <textarea className="w-full rounded border border-neutral-300 bg-white p-2" rows={4} value={names} onChange={(e) => setNames(e.target.value)} />
              </label>
              <input type="file" accept=".csv,.txt" aria-label={t('groups.importFile')}
                onChange={async (e) => { const file = e.target.files?.[0]; if (file) setNames(await file.text()) }} />
              {parsed.length > open.length && <p className="text-red-700">{t('groups.tooMany', { names: parsed.length, rooms: open.length })}</p>}
              <ul className="text-sm">
                {parsed.slice(0, open.length).map((n, i) => <li key={open[i].id}>{open[i].number} → {n.first_name} {n.last_name}</li>)}
              </ul>
              <ErrorMessage error={rooming.error} />
              <Button disabled={!parsed.length || parsed.length > open.length || rooming.isPending}
                onClick={() => rooming.mutate({ entries: parsed.map((n, i) => ({ reservation_id: open[i].id, ...n })) })}>
                {t('groups.saveRooming')}
              </Button>
            </section>
          )}
        </>
      )}
    </AdminPage>
  )
}

/** Liste d'attente (6.9) : inscription quand un type est complet, conversion à la libération. */
export function WaitlistPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const { establishmentId, canHere } = useOrganisation()
  const { types } = useCatalogue()
  const list = useHereQuery<Entry[]>('pms/waitlist')
  const [customer, setCustomer] = useState<Chosen>(null)
  const add = useOrgMutation<Entry, Record<string, string>>((v) => ({
    path: 'pms/waitlist', here: true,
    body: {
      customer_id: customer?.id, room_type_id: v.room_type_id, arrival: v.arrival, departure: v.departure,
      adults: Number(v.adults || 1), notes: v.notes ?? '',
    },
  }), () => setCustomer(null))
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.waitlist')} />
  return (
    <AdminPage title={t('menu.pms.waitlist')} loading={list.isPending} error={list.error}>
      {list.data?.length === 0 && <p>{t('waitlist.none')}</p>}
      <ul className="divide-y">{list.data?.map((entry) => <WaitlistRow key={entry.id} entry={entry} />)}</ul>
      {canHere('reservation.create') && (
        <section className="space-y-2">
          <h2 className="font-medium">{t('waitlist.add')}</h2>
          <CustomerChooser label={t('booking.customer')} chosen={customer} onChoose={setCustomer} />
          {types.length > 0 && (
            <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('waitlist.register')}>
              <Select name="room_type_id" label={t('pms.type')} defaultValue={params.get('type') ?? undefined}>
                {types.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}
              </Select>
              <div className="grid grid-cols-2 gap-3">
                <Field name="arrival" type="date" label={t('quote.arrival')} required defaultValue={params.get('arrival') ?? ''} />
                <Field name="departure" type="date" label={t('quote.departure')} required defaultValue={params.get('departure') ?? ''} />
              </div>
              <Field name="adults" type="number" min="1" label={t('quote.adults')} defaultValue={params.get('adults') ?? '2'} />
              <Field name="notes" label={t('booking.notes')} maxLength={300} />
            </Form>
          )}
        </section>
      )}
    </AdminPage>
  )
}

function WaitlistRow({ entry }: { entry: Entry }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const { plans, sources } = useCatalogue()
  const [opened, setOpened] = useState(false)
  const [key] = useState(newKey)
  const direct = sources.filter((s) => s.category === 'direct')
  const convert = useOrgMutation<Reservation, Record<string, string>>((v) => ({
    path: `pms/waitlist/${entry.id}/convert`, here: true, headers: { 'Idempotency-Key': key },
    body: {
      plan_id: v.plan_id, source_id: v.source_id,
      override_reason: v.credit_reason ?? '', accept_over_limit: !!v.credit_reason,
    },
  }), (r) => navigate(`/reservations/${r.id}`))
  const withdraw = useOrgMutation<null, void>(() => ({ path: `pms/waitlist/${entry.id}/withdraw`, here: true }))
  return (
    <li className="space-y-1 py-2">
      <p>
        <strong>{entry.customer_name}</strong> · {entry.room_type_code} · {entry.arrival} → {entry.departure}{' '}
        <span className={entry.free > 0 ? 'text-emerald-700' : 'text-neutral-600'}>
          · {entry.free > 0 ? t('booking.free', { count: entry.free }) : t('waitlist.stillFull')}
        </span>
      </p>
      {entry.notes && <p className="text-sm italic">{entry.notes}</p>}
      <div className="flex gap-3">
        {entry.free > 0 && canHere('reservation.create') && (
          <button type="button" className="underline" onClick={() => setOpened(!opened)}>{t('waitlist.convert')}</button>
        )}
        {canHere('reservation.edit') && (
          <button type="button" className="underline" onClick={() => window.confirm(t('waitlist.withdrawConfirm')) && withdraw.mutate()}>{t('waitlist.withdraw')}</button>
        )}
      </div>
      {opened && (
        <Form onSubmit={convert.mutate} pending={convert.isPending} error={convert.error} submit={t('booking.create')}>
          <Select name="plan_id" label={t('tariffs.plan')}>{plans.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}</Select>
          <Select name="source_id" label={t('booking.source')}>{direct.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select>
        </Form>
      )}
      <OverLimit error={convert.error} onAccept={(reason) => convert.mutate({ ...convert.variables, credit_reason: reason } as Record<string, string>)} />
      <ErrorMessage error={withdraw.error} />
    </li>
  )
}

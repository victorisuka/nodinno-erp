import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ComplaintLine } from './ComplaintLine'
import type { ComplaintRow } from './complaints'
import { ConsentPanel } from './ConsentPanel'
import { NewDataRequest } from './DataRequestsPage'
import { KnowledgePanel } from './KnowledgePanel'
import type { Page } from './model'
import { CrmPage, Pager } from './shared'
import { CustomerSegments } from './WhySegment'

type Schemas = components['schemas']
type Profile = Schemas['CustomerProfile']
type Fact = Schemas['Fact']

/** Ce que chaque filtre du fil réunit. */
const KINDS: Record<string, Fact['kind'][]> = {
  stays: ['stay'],
  reservations: ['reservation', 'cancellation', 'no_show'],
  visits: ['visit'],
  events: ['event', 'event_cancelled'],
  invoices: ['invoice', 'credit_note'],
}

/** Fiche d'un client : ce qui aide à le recevoir, puis son passé (E235). */
export function GuestProfilePage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [kind, setKind] = useState('')
  const profile = useHereQuery<Profile>(`crm/profiles/${id}`)
  const p = profile.data
  return (
    <CrmPage title={p?.name ?? t('menu.crm.profiles')} subtitle={p && [p.number, p.company].filter(Boolean).join(' · ')}
      loading={profile.isPending && !!establishmentId} error={profile.error}>
      {p && (
        <>
          <Identity profile={p} />
          <Brief profile={p} onPick={setKind} />
          <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-2 lg:grid-rows-[auto_auto_auto_auto_auto_auto_1fr]">
            <KnowledgePanel customerId={id} person={p.kind === 'personne'} />
            {canHere('customer_profile.view_amounts') && <Amounts key={id} id={id} />}
            {p.kind === 'societe' && <Travellers rows={p.travellers} />}
            {canHere('complaint.view') && <Complaints key={`plaintes${id}`} id={id} name={p.name} />}
            {canHere('segment.view') && <CustomerSegments key={`segments${id}`} id={id} />}
            <ConsentPanel customerId={id} />
            <NewDataRequest key={`demande${id}`} customerId={id} />
            <Timeline key={`${id}${kind}`} profile={p} kind={kind} onKind={setKind} />
          </div>
        </>
      )}
    </CrmPage>
  )
}

function Identity({ profile: p }: { profile: Profile }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <section className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <Badge>{t(`profiles.kinds.${p.kind}`)}</Badge>
        {p.measures.returning && <Badge tone="good">{t('profiles.returning')}</Badge>}
        {p.elsewhere && <Badge tone="info">{t('profiles.elsewhere')}</Badge>}
        {p.company_id && <Link className="underline" to={`/historique-clients/${p.company_id}`}>{p.company}</Link>}
      </p>
      <p>{p.contacts.map((c) => c.value).join(' · ') || t('crm.noContact')}</p>
      {p.next_reservation && (
        <p>
          {t('profiles.next')}{' '}
          {canHere('reservation.view')
            ? <Link className="underline" to={`/reservations/${p.next_reservation.id}`}>{p.next_reservation.number}</Link>
            : p.next_reservation.number}{', '}
          {t('profiles.period', { from: showDates(p.next_reservation.arrival), to: showDates(p.next_reservation.departure) })}, {p.next_reservation.establishment}
        </p>
      )}
      {canHere('customer.view') && <p><Link className="text-sm underline" to={`/clients/${p.customer_id}`}>{t('profiles.card')}</Link></p>}
    </section>
  )
}

/** Chaque mesure ouvre les faits qui la composent (12.4). */
function Brief({ profile: { measures: m }, onPick }: { profile: Profile; onPick: (kind: string) => void }) {
  const { t } = useTranslation()
  const cells: [string, string | number, string][] = [
    [t('profiles.lastVisit'), m.last_visit_on ? showDates(m.last_visit_on) : t('profiles.never'), ''],
    [t('profiles.columns.stays'), m.stays, 'stays'],
    [t('profiles.columns.nights'), m.nights, 'stays'],
    [t('profiles.columns.visits'), m.visits, 'visits'],
    [t('profiles.columns.events'), m.events, 'events'],
    [t('profiles.noShows'), t('profiles.noShowsOf', { count: m.no_shows, due: m.due }), 'reservations'],
  ]
  return (
    <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
      {cells.map(([label, value, kind]) => (
        <div key={label}>
          <dt className="text-sm text-neutral-600">{label}</dt>
          <dd className="text-lg font-semibold tabular-nums">
            {kind ? <button type="button" className="text-left underline decoration-dotted underline-offset-4" aria-label={t('profiles.showFacts', { label, value })} onClick={() => onPick(kind)}>{value}</button> : value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function Timeline({ profile, kind, onKind }: { profile: Profile; kind: string; onKind: (kind: string) => void }) {
  const { t } = useTranslation()
  const [place, setPlace] = useState('')
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ page: String(page), ...(place ? { establishment: place } : {}) })
  for (const value of KINDS[kind] ?? []) query.append('kind', value)
  const list = useHereQuery<Page<Fact>>(`crm/profiles/${profile.customer_id}/timeline?${query}`)
  return (
    <section className="space-y-3 lg:col-start-2 lg:row-span-6 lg:row-start-1">
      <CardTitle>{t('profiles.history')}</CardTitle>
      <div className="form-grid">
        <Select label={t('profiles.show')} value={kind} onChange={(e) => onKind(e.target.value)}>
          <option value="">{t('common.all')}</option>
          {Object.keys(KINDS).map((k) => <option key={k} value={k}>{t(`profiles.filters.${k}`)}</option>)}
        </Select>
        {profile.establishments.length > 1 && (
          <Select label={t('profiles.place')} value={place} onChange={(e) => { setPlace(e.target.value); setPage(1) }}>
            <option value="">{t('common.all')}</option>
            {profile.establishments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </Select>
        )}
      </div>
      {kind === 'stays' && <p className="text-sm text-neutral-600">{t('profiles.sameDates')}</p>}
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('profiles.noFact')}</p>}
      <ol className="divide-y">
        {list.data?.results.map((fact) => (
          <li key={fact.id} className="py-2">
            <p><strong>{t(fact.kind === 'stay' && !fact.done ? 'profiles.facts.staying' : `profiles.facts.${fact.kind}`)}</strong> <span className="text-neutral-600">{fact.reference}</span></p>
            <p className="text-sm text-neutral-600">{[showDates(fact.occurred_on), ...describe(fact, t), fact.establishment].filter(Boolean).join(' · ')}</p>
          </li>
        ))}
      </ol>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

function describe(fact: Fact, t: ReturnType<typeof useTranslation>['t']) {
  const period = fact.starts_on && fact.ends_on && fact.starts_on !== fact.ends_on
    ? t('profiles.period', { from: showDates(fact.starts_on), to: showDates(fact.ends_on) }) : ''
  return [
    period,
    fact.kind === 'stay' && t('profiles.nights', { count: fact.nights }),
    fact.kind === 'stay' && !fact.main && t('profiles.companion'),
    fact.detail && t(`banquets.types.${fact.detail}`),
    fact.covers > 0 && t('profiles.people', { count: fact.covers }),
  ]
}

/** Chaque ouverture est journalisée : les montants ne se chargent qu'à la demande. */
function Amounts({ id }: { id: string }) {
  const { t } = useTranslation()
  const load = useOrgMutation<Schemas['ProfileAmounts'], void>(() => ({ path: `crm/profiles/${id}/amounts`, method: 'GET', here: true, reads: true }))
  const { data, isPending } = load
  return (
    <section className="space-y-3">
      <CardTitle action={<Button disabled={isPending} onClick={() => (data ? load.reset() : load.mutate())}>{t(data ? 'common.close' : 'profiles.showAmounts')}</Button>}>{t('profiles.amounts')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('profiles.amountsHelp')}</p>
      {isPending && <Loading />}
      <ErrorMessage error={load.error} />
      {data?.totals.length === 0 && <p>{t('profiles.noAmount')}</p>}
      {data?.totals.map((row) => (
        <dl key={row.currency} className="grid grid-cols-3 gap-4">
          {([['paid', row.paid], ['year', row.year], ['average', row.average]] as const).map(([name, value]) => (
            <div key={name}><dt className="text-sm text-neutral-600">{t(`profiles.${name}`)}</dt><dd className="font-semibold tabular-nums">{value === null ? '–' : amount(value, row.currency)}</dd></div>
          ))}
        </dl>
      ))}
      {data?.covered.map((row) => <p key={`${row.own_company}${row.currency}`}>{t(row.own_company ? 'profiles.coveredByCompany' : 'profiles.coveredByOther', { value: amount(row.amount, row.currency) })}</p>)}
      {!!data?.pieces.length && (
        <details>
          <summary className="cursor-pointer underline">{t('profiles.pieces', { count: data.pieces_total })}</summary>
          <ul className="divide-y text-sm">
            {data.pieces.map((piece) => (
              <li key={`${piece.kind}${piece.reference}`} className="flex flex-wrap justify-between gap-2 py-2">
                <span>{[showDates(piece.occurred_on), piece.reference, piece.establishment, piece.kind === 'covered' && t('profiles.paidBy', { name: piece.payer || t('profiles.other') })].filter(Boolean).join(' · ')}</span>
                <span className="tabular-nums">{amount(piece.amount, piece.currency)}</span>
              </li>
            ))}
          </ul>
          {data.pieces_total > data.pieces.length && <p className="text-sm">{t('profiles.piecesCut', { count: data.pieces.length })}</p>}
        </details>
      )}
    </section>
  )
}

function Complaints({ id, name }: { id: string; name: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<Page<ComplaintRow>>(`crm/complaints?customer=${id}`)
  return (
    <section className="space-y-3">
      <CardTitle action={canHere('complaint.create') && <Link className="underline" to="/reclamations/nouvelle" state={{ customer: { id, name } }}>{t('complaints.new')}</Link>}>{t('complaints.ofGuest')}</CardTitle>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('complaints.noneOfGuest')}</p>}
      <ul className="divide-y">{list.data?.results.map((row) => <ComplaintLine key={row.id} row={row} status />)}</ul>
    </section>
  )
}

function Travellers({ rows }: { rows: Profile['travellers'] }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('profiles.travellers')}</CardTitle>
      {rows.length === 0 && <p>{t('profiles.noTraveller')}</p>}
      <ul className="divide-y">
        {rows.map((row) => (
          <li key={row.customer_id} className="flex flex-wrap justify-between gap-2 py-2">
            <Link className="underline" to={`/historique-clients/${row.customer_id}`}>{row.name}</Link>
            <span className="text-sm text-neutral-600">{[t('profiles.stays', { count: row.stays }), t('profiles.nights', { count: row.nights }), row.last_visit_on && t('profiles.lastVisitOn', { date: showDates(row.last_visit_on) })].filter(Boolean).join(' · ')}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

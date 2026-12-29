import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { PointsPanel } from '@/features/crm/PointsPanel'
import { amount } from '@/features/socle/billing'
import { PaymentForm } from '@/features/socle/PaymentForm'
import { OverLimit } from './OverLimit'

type Schemas = components['schemas']
type Reservation = Schemas['Reservation']
type Folio = Schemas['Folio']
type Charge = Schemas['Charge']
type Family = Schemas['Family']
type CustomerRow = Schemas['CustomerRow']
const KINDS = ['nuitee', 'supplement', 'service', 'ajustement'] as const

/**
 * Folios du séjour (section 8) : charges immuables, corrections et transferts par charges
 * opposées, encaissement, facture par le Socle.
 */
export function FolioPanel({ reservation: r }: { reservation: Reservation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<Folio[]>(`pms/reservations/${r.id}/folios`)
  const live = r.status === 'arrivee'
  const canPost = live && canHere('folio.post')
  const nights = useOrgMutation<Folio[], void>(() => ({ path: `pms/reservations/${r.id}/post-nights`, here: true }))
  const supplement = useOrgMutation<Folio[], string>((which) => ({
    path: `pms/reservations/${r.id}/supplements`, here: true, body: { which },
  }))
  const [form, setForm] = useState<'' | 'charge' | 'folio'>('')
  if (!r.stay) return null
  const folios = list.data ?? []
  const open = folios.filter((f) => f.status === 'ouvert')
  return (
    <section className="space-y-3">
      <h2 className="font-medium">{t('folio.title')}</h2>
      <ErrorMessage error={list.error ?? nights.error ?? supplement.error} />
      {canPost && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setForm(form === 'charge' ? '' : 'charge')}>{t('folio.addCharge')}</Button>
          <Button disabled={nights.isPending} onClick={() => nights.mutate()}>{t('folio.postNights')}</Button>
          {(['early_check_in', 'late_check_out'] as const).map((which) => (
            <Button key={which} disabled={supplement.isPending}
              onClick={() => window.confirm(t('folio.supplementConfirm')) && supplement.mutate(which)}>
              {t(`folio.supplements.${which}`)}
            </Button>
          ))}
          <Button onClick={() => setForm(form === 'folio' ? '' : 'folio')}>{t('folio.openFolio')}</Button>
        </div>
      )}
      <RoomCharges reservation={r} editable={canPost} />
      {form === 'charge' && <ChargeForm reservation={r} folios={open} onDone={() => setForm('')} />}
      {form === 'folio' && <NewFolioForm reservation={r} onDone={() => setForm('')} />}
      {folios.map((folio) => <FolioCard key={folio.id} folio={folio} others={open.filter((f) => f.id !== folio.id)} live={live} />)}
    </section>
  )
}

const MODES = ['permise', 'bloquee', 'au_dela_du_plafond'] as const

/** Le client peut-il mettre ses additions du restaurant sur la chambre ? */
function RoomCharges({ reservation: r, editable }: { reservation: Reservation; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const now = useHereQuery<Schemas['RoomCharges']>(`pms/reservations/${r.id}/room-charges`)
  const [asking, setAsking] = useState(false)
  const save = useOrgMutation<Schemas['RoomCharges'], Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}/room-charges`, method: 'PUT', here: true, body: { mode: v.mode, reason: v.reason ?? '' },
  }), () => setAsking(false))
  if (!now.data) return <ErrorMessage error={now.error} />
  return (
    <div className="space-y-2 text-sm">
      <p className="flex flex-wrap items-center gap-2">
        {t('folio.roomCharges.title')} : <strong>{t(`folio.roomCharges.${now.data.mode}`)}</strong>{now.data.reason && ` (${now.data.reason})`}
        {editable && <Button aria-expanded={asking} onClick={() => setAsking(!asking)}>{t('folio.roomCharges.change')}</Button>}
      </p>
      {asking && (
        <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
          <Select name="mode" label={t('folio.roomCharges.title')} defaultValue={now.data.mode}>
            {MODES.filter((m) => m !== 'au_dela_du_plafond' || canHere('credit.override')).map((m) => <option key={m} value={m}>{t(`folio.roomCharges.${m}`)}</option>)}
          </Select>
          <Field name="reason" label={t('folio.roomCharges.reason')} maxLength={200} defaultValue={now.data.reason} />
        </Form>
      )}
    </div>
  )
}

function FolioCard({ folio, others, live }: { folio: Folio; others: Folio[]; live: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [paying, setPaying] = useState(false)
  const [using, setUsing] = useState(false)
  const open = folio.status === 'ouvert'
  // À régler au départ : le solde, plus les nuitées qui seront alors postées.
  const toSettle = (Number(folio.balance) + Number(folio.pending_nights)).toFixed(2)
  const invoice = useOrgMutation<null, void>(() => ({ path: `pms/folios/${folio.id}/invoice`, here: true }))
  return (
    <div className="space-y-2 rounded border border-neutral-300 p-3">
      <p className="font-medium">
        {t('folio.folio', { n: folio.sequence })} · {folio.payer_name} · {t(`folio.statuses.${folio.status}`)}
        {folio.routes.length > 0 && ` · ${t('folio.routedHere', { kinds: folio.routes.map((k) => t(`folio.kinds.${k}`)).join(', ') })}`}
        {folio.invoice_id && (
          <> · <Link className="underline" to={`/factures/${folio.invoice_id}`}>{folio.invoice_number}</Link></>
        )}
      </p>
      {folio.charges.length === 0 && <p className="text-sm">{t('folio.empty')}</p>}
      {folio.charges.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left">
              <th>{t('folio.date')}</th><th>{t('folio.label')}</th><th>{t('folio.quantity')}</th>
              <th>{t('taxes.totalHt')}</th><th>{t('taxes.total')}</th><th />
            </tr>
          </thead>
          <tbody>
            {folio.charges.map((c) => (
              <ChargeRow key={c.id} charge={c} folio={folio} others={others} editable={live && open} />
            ))}
          </tbody>
        </table>
      )}
      <p>
        {t('folio.totals', {
          charged: amount(folio.charged, folio.currency),
          credit: amount(folio.credit, folio.currency),
          balance: amount(folio.balance, folio.currency),
        })}
      </p>
      {Number(folio.pending_nights) > 0 && (
        <p className="text-sm">
          {t('folio.pendingNights', {
            nights: amount(folio.pending_nights, folio.currency),
            total: amount(toSettle, folio.currency),
          })}
        </p>
      )}
      {open && (
        <div className="flex flex-wrap gap-2">
          {canHere('payment.create') && <Button variant="primary" onClick={() => setPaying(!paying)}>{t('folio.pay')}</Button>}
          {live && canHere('loyalty_account.redeem') && <Button aria-expanded={using} onClick={() => setUsing(!using)}>{t('points.button')}</Button>}
          {canHere('folio.post') && (
            <Button disabled={invoice.isPending} onClick={() => window.confirm(t('folio.invoiceConfirm')) && invoice.mutate()}>
              {t('folio.invoiceNow')}
            </Button>
          )}
        </div>
      )}
      <ErrorMessage error={invoice.error} />
      {using && open && <div className="rounded border border-neutral-300 p-3"><PointsPanel context="folio" target={folio.id} onDone={() => setUsing(false)} /></div>}
      {paying && (
        <PaymentForm
          customer={{ id: folio.payer_id, name: folio.payer_name }}
          originType="folio"
          originId={folio.id}
          amount={Number(toSettle) > 0 ? toSettle : undefined}
          onDone={() => setPaying(false)}
        />
      )}
    </div>
  )
}

function ChargeRow({ charge: c, folio, others, editable }: { charge: Charge; folio: Folio; others: Folio[]; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const correct = useOrgMutation<null, string>((reason) => ({ path: `pms/charges/${c.id}/correct`, here: true, body: { reason } }))
  const transfer = useOrgMutation<null, { folioId: string; reason: string; accept?: boolean }>(({ folioId, reason, accept }) => ({
    path: `pms/charges/${c.id}/transfer`, here: true, body: { folio_id: folioId, reason, accept_over_limit: !!accept },
  }))
  const live = editable && !c.cancelled && !c.reverses_id
  // Le point de vente, la blanchisserie et la fidélité corrigent chez eux ce qu'ils ont porté ici.
  const ours = !['pos', 'blanchisserie', 'fidelite'].includes(c.origin)
  return (
    <tr className={`border-t ${c.cancelled ? 'text-neutral-400 line-through' : ''}`}>
      <td>{c.operating_date}</td>
      <td>
        {c.label}
        {c.reason && <span className="block text-xs text-neutral-600 no-underline">{c.reason}</span>}
        <ErrorMessage error={correct.error ?? transfer.error} />
        <OverLimit error={transfer.error} onAccept={(reason) => transfer.variables && transfer.mutate({ ...transfer.variables, reason, accept: true })} />
      </td>
      <td>{c.quantity}</td>
      <td>{amount(c.total_ht, folio.currency)}</td>
      <td>{amount(c.total, folio.currency)}</td>
      <td className="space-x-2 whitespace-nowrap">
        {live && ours && canHere('folio.post') && (
          <button type="button" className="underline" onClick={() => {
            const reason = window.prompt(t('folio.correctReason'))
            if (reason?.trim()) correct.mutate(reason)
          }}>{t('folio.correct')}</button>
        )}
        {live && c.origin !== 'fidelite' && canHere('folio.transfer') && others.map((target) => (
          <button key={target.id} type="button" className="underline" onClick={() => {
            const reason = window.prompt(t('folio.transferReason', { n: target.sequence }))
            if (reason?.trim()) transfer.mutate({ folioId: target.id, reason })
          }}>{t('folio.transferTo', { n: target.sequence })}</button>
        ))}
      </td>
    </tr>
  )
}

function ChargeForm({ reservation: r, folios, onDone }: { reservation: Reservation; folios: Folio[]; onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const families = useHereQuery<Family[]>('socle/sales-families')
  const [price, setPrice] = useState('')
  const post = useOrgMutation<Folio[], Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}/charges`,
    here: true,
    body: {
      label: v.label, quantity: v.quantity || '1', unit_price: v.unit_price, family: v.family,
      folio_id: v.folio_id || null, reason: v.credit_reason || (v.reason ?? ''),
      accept_over_limit: !!v.credit_reason,
    },
  }), onDone)
  return (
    <form className="space-y-2 rounded border border-neutral-300 p-3"
      onSubmit={(e) => { e.preventDefault(); post.mutate(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>) }}>
      {canHere('laundry_ticket.create') && <p className="text-sm text-neutral-600">{t('folio.laundryHint')} <Link className="underline" to="/linge/tickets">{t('menu.laundry.tickets')}</Link></p>}
      <Field name="label" label={t('folio.label')} required maxLength={200} />
      <div className="grid grid-cols-2 gap-3">
        <Field name="quantity" type="number" min="0.01" step="0.01" defaultValue="1" label={t('folio.quantity')} />
        <Field name="unit_price" type="number" step="0.01" required label={t('folio.unitPrice')} value={price} onChange={(e) => setPrice(e.target.value)} />
        <Select name="family" label={t('folio.family')}>
          {families.data?.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
        </Select>
        <Select name="folio_id" label={t('folio.target')}>
          <option value="">{t('folio.automatic')}</option>
          {folios.map((f) => <option key={f.id} value={f.id}>{t('folio.folio', { n: f.sequence })} · {f.payer_name}</option>)}
        </Select>
      </div>
      {Number(price) < 0 && <Field name="reason" label={t('folio.negativeReason')} required />}
      <ErrorMessage error={post.error} />
      <OverLimit error={post.error} onAccept={(reason) => post.mutate({ ...post.variables, credit_reason: reason } as Record<string, string>)} />
      <Button type="submit" disabled={post.isPending}>{t('folio.post')}</Button>
    </form>
  )
}

function NewFolioForm({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [payer, setPayer] = useState<{ id: string; name: string } | null>(null)
  const [routes, setRoutes] = useState<string[]>([])
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`, search.length >= 2)
  const create = useOrgMutation<Folio[], void>(() => ({
    path: `pms/reservations/${r.id}/folios`, here: true, body: { payer_id: payer?.id, routes },
  }), onDone)
  return (
    <div className="space-y-2 rounded border border-neutral-300 p-3">
      {payer ? (
        <p>{t('folio.payer')} : <strong>{payer.name}</strong>{' '}
          <button type="button" className="underline" onClick={() => setPayer(null)}>{t('invoices.change')}</button></p>
      ) : (
        <>
          <Field label={t('folio.payer')} value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t('booking.typeToFind')} />
          <ul className="text-sm">
            {found.data?.results.slice(0, 8).map((c) => (
              <li key={c.id}><button type="button" className="underline" onClick={() => setPayer({ id: c.id, name: c.name })}>{c.name} ({c.number})</button></li>
            ))}
          </ul>
        </>
      )}
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t('folio.routes')}</legend>
        {KINDS.map((kind) => (
          <label key={kind} className="flex gap-2">
            <input type="checkbox" checked={routes.includes(kind)}
              onChange={(e) => setRoutes(e.target.checked ? [...routes, kind] : routes.filter((k) => k !== kind))} />
            {t(`folio.kinds.${kind}`)}
          </label>
        ))}
      </fieldset>
      <ErrorMessage error={create.error} />
      <Button disabled={!payer || create.isPending} onClick={() => create.mutate()}>{t('folio.openFolio')}</Button>
    </div>
  )
}

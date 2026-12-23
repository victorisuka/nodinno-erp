import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { PendingOrders } from '@/features/pos/PendingOrders'
import { amount, openPdf } from './billing'
import { ExportPanel } from './ExportPanel'

type Register = components['schemas']['CashRegister']
type Session = components['schemas']['CashSession']
type Count = Session['counts'][number]
type SessionRow = components['schemas']['CashSessionRow']

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

/** E53 Ma caisse : ouverture, mouvements, clôture et comptage (section 7). */
export function CashPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  // 204 quand le caissier n'a pas de session : le client renvoie alors null.
  const current = useHereQuery<Session | null>('socle/cash-sessions/current')
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.cash')} />
  return (
    <AdminPage title={t('menu.socle.cash')} loading={current.isPending} error={current.error}>
      {current.isSuccess && (current.data?.id ? <SessionSheet session={current.data} /> : <OpenSession />)}
      <RecentSessions status="fermee,validee" title={t('cash.history')} />
    </AdminPage>
  )
}

function OpenSession() {
  const { t } = useTranslation()
  const registers = useHereQuery<Register[]>('socle/cash-registers')
  const [registerId, setRegisterId] = useState('')
  const register = registers.data?.find((r) => r.id === (registerId || registers.data?.[0]?.id))
  const open = useOrgMutation<Session, Record<string, string>>((v) => ({
    path: `socle/cash-registers/${register?.id}/sessions`,
    here: true,
    body: v.from_previous === 'on'
      ? { from_previous: true }
      : { floats: Object.fromEntries((register?.currencies ?? []).map((c: string) => [c, v[`float_${c}`] || '0'])) },
  }))
  if (registers.data?.length === 0) return <p>{t('cash.noRegister')}</p>
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-medium">{t('cash.open')}</h2>
      <ul className="text-sm">
        {registers.data?.map((r) => (
          <li key={r.id}>
            <strong>{r.code}</strong> · {r.name} · {r.currencies.join(', ')}
            {r.current_session && ` · ${t('cash.heldBy', { name: (r.current_session as { cashier: string }).cashier })}`}
          </li>
        ))}
      </ul>
      <Select label={t('cash.register')} value={register?.id ?? ''} onChange={(e) => setRegisterId(e.target.value)}>
        {registers.data?.map((r) => <option key={r.id} value={r.id}>{r.code} · {r.name}</option>)}
      </Select>
      <Form key={register?.id} onSubmit={open.mutate} pending={open.isPending} error={open.error} submit={t('cash.openNow')}>
        <p className="text-sm">{t('cash.floatInfo')}</p>
        {register?.currencies.map((c: string) => (
          <Field key={c} name={`float_${c}`} type="number" min="0" step="0.01" defaultValue="0" label={t('cash.float', { currency: c })} />
        ))}
        <label className="flex gap-2"><input type="checkbox" name="from_previous" /> {t('cash.fromPrevious')}</label>
      </Form>
    </section>
  )
}

const MOVES = ['depot', 'retrait', 'depense'] as const

function SessionSheet({ session }: { session: Session }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [key, setKey] = useState(() => crypto.randomUUID())
  const path = `socle/cash-sessions/${session.id}`
  const move = useOrgMutation<Session, Record<string, string>>(
    (v) => ({
      path: `${path}/movements`,
      here: true,
      headers: { 'Idempotency-Key': key },
      body: { kind: v.kind, amount: v.amount, currency: v.currency, reason: v.reason ?? '', reference: v.reference ?? '' },
    }),
    () => setKey(crypto.randomUUID()),
  )
  const closing = useOrgMutation<Session, void>(() => ({ path: `${path}/start-closing`, here: true }))
  const currencies = session.counts.map((c) => c.currency)
  return (
    <div className="space-y-5">
      <p>
        <strong>{t(`cash.statuses.${session.status}`)}</strong> · {session.register_code} · {session.register_name} ·{' '}
        {t('cash.openedAt', { date: new Date(session.opened_at).toLocaleString('fr-FR') })}
      </p>
      <Counts session={session} />
      {session.other_methods.length > 0 && (
        <section className="text-sm">
          <h2 className="font-medium">{t('cash.otherMethods')}</h2>
          {session.other_methods.map((o) => <p key={`${o.method}-${o.currency}`}>{o.method} : {amount(o.total, o.currency)}</p>)}
        </section>
      )}
      <Movements session={session} />
      {session.status === 'ouverte' && (
        <>
          <section className="space-y-2">
            <h2 className="text-lg font-medium">{t('cash.addMovement')}</h2>
            <Form onSubmit={move.mutate} pending={move.isPending} error={move.error} submit={t('cash.record')}>
              <Select name="kind" label={t('cash.kind')}>
                {MOVES.map((k) => <option key={k} value={k}>{t(`cash.kinds.${k}`)}</option>)}
              </Select>
              <Field name="amount" type="number" min="0" step="0.01" label={t('payments.amount')} required />
              <Select name="currency" label={t('paymentMethods.currency')}>
                {currencies.map((c) => <option key={c} value={c}>{c}</option>)}
              </Select>
              <Field name="reason" label={t('operations.reason')} />
              <Field name="reference" label={t('cash.receiptRef')} />
            </Form>
          </section>
          {/* Le point de vente bloque la clôture tant que des commandes attendent ici. */}
          {canHere('order.view') && <PendingOrders sessionId={session.id} />}
          <Button variant="primary" onClick={() => { if (window.confirm(t('cash.confirmClosing'))) closing.mutate() }}>{t('cash.startClosing')}</Button>
          <ErrorMessage error={closing.error} />
        </>
      )}
      {session.status === 'en_cloture' && <CountForm session={session} />}
    </div>
  )
}

/** Comptage par devise ; l'attendu n'apparaît qu'ensuite si le comptage est à l'aveugle. */
function CountForm({ session }: { session: Session }) {
  const { t } = useTranslation()
  // Par devise : nombre de chaque coupure, et « other » pour les pièces et le reste.
  const [typed, setTyped] = useState<Record<string, Record<string, string>>>({})
  const set = (currency: string, key: string, value: string) =>
    setTyped((all) => ({ ...all, [currency]: { ...all[currency], [key]: value } }))
  const quantities = (c: Count) =>
    Object.fromEntries(c.faces.map((face) => [face, Number(typed[c.currency]?.[face]) || 0]).filter(([, n]) => n))
  // En centimes, pour que la somme reste exacte.
  const total = (c: Count) =>
    (Object.entries(quantities(c)).reduce((sum, [face, n]) => sum + Math.round(Number(face) * 100) * Number(n), 0)
      + Math.round((Number(typed[c.currency]?.other) || 0) * 100)) / 100
  const close = useOrgMutation<Session, Record<string, string>>((v) => ({
    path: `socle/cash-sessions/${session.id}/close`,
    here: true,
    body: {
      counted: Object.fromEntries(session.counts.map((c) => [c.currency, total(c).toFixed(2)])),
      denominations: Object.fromEntries(session.counts.map((c) => [c.currency, quantities(c)])),
      reason: v.reason ?? '',
    },
  }))
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('cash.count')}</h2>
      <p className="text-sm">{t(session.blind ? 'cash.blindInfo' : 'cash.countInfo')}</p>
      <Form onSubmit={close.mutate} pending={close.isPending} error={close.error} submit={t('cash.close')}>
        {session.counts.map((c) => (
          <fieldset key={c.currency} className="col-span-full space-y-3">
            <legend className="font-medium">
              {t('cash.countedTotal', { currency: c.currency, total: amount(total(c), c.currency) })}
            </legend>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
              {c.faces.map((face) => (
                <Field key={face} type="number" min="0" max="999999" step="1" inputMode="numeric"
                  label={t('cash.face', { face: Number(face).toLocaleString('fr-FR'), currency: c.currency })}
                  value={typed[c.currency]?.[face] ?? ''} onChange={(e) => set(c.currency, face, e.target.value)} />
              ))}
              <Field type="number" min="0" step="0.01" inputMode="decimal"
                label={t(c.faces.length ? 'cash.other' : 'cash.counted', { currency: c.currency })}
                // Un tiroir vide se déclare : rien de saisi n'est pas un comptage.
                required={Object.values(typed[c.currency] ?? {}).every((v) => v === '')}
                value={typed[c.currency]?.other ?? ''} onChange={(e) => set(c.currency, 'other', e.target.value)} />
            </div>
          </fieldset>
        ))}
        <Field name="reason" label={t('cash.discrepancyReason')} />
      </Form>
    </section>
  )
}

/** Rapport de caisse à imprimer et à signer, une fois la session fermée (décision 0039). */
function ReportButton({ id }: { id: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [error, setError] = useState<unknown>(null)
  const show = () => {
    setError(null)
    openPdf(`socle/cash-sessions/${id}/report`, { organisationId, establishmentId }).catch(setError)
  }
  return (
    <>
      <Button onClick={show}>{t('cash.report')}</Button>
      <ErrorMessage error={error} />
    </>
  )
}

function Counts({ session }: { session: Session }) {
  const { t } = useTranslation()
  const detailed = session.counts.filter((c) => c.denominations.length > 0)
  return (
    <div className="space-y-2 overflow-x-auto">
      <table className="text-sm">
        <thead>
          <tr className="text-left">
            <th className="pr-4">{t('paymentMethods.currency')}</th><th className="pr-4">{t('cash.floatShort')}</th>
            <th className="pr-4">{t('cash.expected')}</th><th className="pr-4">{t('cash.countedShort')}</th><th>{t('cash.difference')}</th>
          </tr>
        </thead>
        <tbody>
          {session.counts.map((c) => (
            <tr key={c.currency} className="border-t">
              <td className="pr-4">{c.currency}</td>
              <td className="pr-4">{amount(c.opening_float, c.currency)}</td>
              <td className="pr-4">{c.expected === null ? t('cash.hidden') : amount(c.expected, c.currency)}</td>
              <td className="pr-4">{c.counted === null ? '—' : amount(c.counted, c.currency)}</td>
              <td className={Number(c.difference) ? 'font-medium text-red-700' : ''}>
                {c.difference === null ? '—' : amount(c.difference, c.currency)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {detailed.map((c) => (
        <p key={c.currency} className="text-sm">
          {t('cash.faces', {
            currency: c.currency,
            list: c.denominations.map((d) => `${d.quantity} × ${Number(d.face).toLocaleString('fr-FR')}`).join(', '),
          })}
        </p>
      ))}
    </div>
  )
}

function Movements({ session }: { session: Session }) {
  const { t } = useTranslation()
  if (session.movements.length === 0) return <p className="text-sm">{t('cash.noMovement')}</p>
  return (
    <section>
      <h2 className="text-lg font-medium">{t('cash.movements')}</h2>
      <ul className="text-sm">
        {session.movements.map((m, index) => (
          <li key={index}>
            {new Date(m.created_at).toLocaleTimeString('fr-FR')} · {t(`cash.kinds.${m.kind}`)} · {amount(m.amount, m.currency)}
            {m.payment_number && ` · ${m.payment_number}`}{m.reason && ` · ${m.reason}`}{m.reference && ` · ${m.reference}`}
          </li>
        ))}
      </ul>
    </section>
  )
}

function RecentSessions({ status, title }: { status: string; title: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const sells = canHere('bill.view') || canHere('pos_report.view')
  const list = useHereQuery<SessionRow[]>(`socle/cash-sessions?status=${status}`)
  if (!list.data?.length) return null
  return (
    <section className="text-sm">
      <h2 className="font-medium">{title}</h2>
      {list.data.slice(0, 10).map((s) => (
        <div key={s.id} className="flex flex-wrap items-center gap-3 py-1">
          <span>
            {s.register_code} · {s.cashier} · {new Date(s.opened_at).toLocaleString('fr-FR')} · {t(`cash.statuses.${s.status}`)}
            {s.has_difference && ` · ${t('cash.withDifference')}`}
          </span>
          <ReportButton id={s.id} />
          {sells && <Link className="underline" to={`/rapports-de-vente/caisse/${s.id}`}>{t('cash.salesReport')}</Link>}
        </div>
      ))}
    </section>
  )
}

/** E54 Validation de caisse : sessions fermées, écarts, sessions oubliées (RG-CAI-06, 09). */
export function CashValidationPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<SessionRow[]>('socle/cash-sessions?status=ouverte,en_cloture,fermee')
  const [chosen, setChosen] = useState<string | null>(null)
  if (!establishmentId) return <NeedEstablishment title={t('menu.socle.cashValidation')} />
  return (
    <AdminPage title={t('menu.socle.cashValidation')} loading={list.isPending} error={list.error}>
      {list.data?.length === 0 && <p>{t('cash.nothingToValidate')}</p>}
      <ul className="divide-y">
        {list.data?.map((s) => (
          <li key={s.id} className="py-2">
            <button type="button" className="underline" onClick={() => setChosen(chosen === s.id ? null : s.id)}>
              {s.register_code} · {s.cashier}
            </button>{' '}
            · {t(`cash.statuses.${s.status}`)} · {new Date(s.opened_at).toLocaleString('fr-FR')}
            {s.forgotten && <strong className="text-red-700"> · {t('cash.forgotten')}</strong>}
            {s.has_difference && <strong className="text-amber-700"> · {t('cash.withDifference')}</strong>}
            {chosen === s.id && <ValidateSession id={s.id} />}
          </li>
        ))}
      </ul>
      <RecentSessions status="validee" title={t('cash.validated')} />
      <ExportPanel path="socle/exports/cash-sessions" info={t('export.cash')} />
    </AdminPage>
  )
}

function ValidateSession({ id }: { id: string }) {
  const { t } = useTranslation()
  const session = useHereQuery<Session>(`socle/cash-sessions/${id}`)
  const validate = useOrgMutation<Session, Record<string, string>>((v) => ({
    path: `socle/cash-sessions/${id}/validate`,
    here: true,
    body: { note: v.note ?? '' },
  }))
  const force = useOrgMutation<Session, void>(() => ({ path: `socle/cash-sessions/${id}/force-closing`, here: true }))
  const s = session.data
  if (!s) return null
  return (
    <div className="mt-2 space-y-3 rounded border border-neutral-300 p-3">
      <Counts session={s} />
      {s.discrepancy_reason && <p className="text-sm">{t('cash.reasonGiven', { reason: s.discrepancy_reason })}</p>}
      <Movements session={s} />
      {s.status === 'fermee' && <ReportButton id={s.id} />}
      {s.status === 'fermee' && (
        <Form onSubmit={validate.mutate} pending={validate.isPending} error={validate.error} submit={t('cash.validate')}>
          <Field name="note" label={t('cash.validationNote')} />
        </Form>
      )}
      {s.status === 'en_cloture' && <CountForm session={s} />}
      {s.status === 'ouverte' && s.forgotten && (
        <>
          <Button variant="danger" onClick={() => force.mutate()}>{t('cash.forceClosing')}</Button>
          <ErrorMessage error={force.error} />
        </>
      )}
      <Link className="text-sm underline" to="/encaissements">{t('menu.socle.payments')}</Link>
    </div>
  )
}

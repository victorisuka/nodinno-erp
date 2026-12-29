import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { ACCOUNT_TONES, count, missing, pointsOf, type Account, type Colleague, type Movement } from './loyalty'
import type { Page } from './model'
import { CrmPage, Pager } from './shared'

/** Un compte : niveau, solde, et tout ce qui l'a changé. */
export function LoyaltyAccountPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<Account>(`crm/loyalty/accounts/${id}`)
  const a = found.data
  const left = a && missing(a)
  return (
    <CrmPage title={a ? a.customer || t('loyalty.anonymous') : t('menu.crm.loyalty')} subtitle={a && t('loyalty.number', { number: a.number })} back="/fidelite" loading={found.isPending} error={found.error}
      actions={a?.customer_id && canHere('customer.view') && <Link className="underline" to={`/clients/${a.customer_id}`}>{t('loyalty.openCustomer')}</Link>}>
      {a && (
        <>
          <section className="space-y-4">
            {a.status !== 'actif' && <p><Badge tone={ACCOUNT_TONES[a.status]}>{t(`loyalty.statuses.${a.status}`)}</Badge></p>}
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Fact name={t('loyalty.balance')} value={count(a.balance)} />
              <Fact name={t('loyalty.level')} value={a.level} />
              <Fact name={t('loyalty.nightsYear')} value={count(a.nights_year)} />
              <Fact name={t('loyalty.pointsYear')} value={count(a.points_year)} />
            </dl>
            {a.reserved > 0 && <p>{t('loyalty.reserved', { count: a.reserved, n: count(a.reserved) })}</p>}
            {a.balance < 0 && <p>{t('loyalty.negative')}</p>}
            {a.next && left && (
              <p>{t('loyalty.next', { name: a.next.name, what: [left.nights !== null && t('loyalty.nights', { count: left.nights }), left.points !== null && t('loyalty.points', { count: left.points, n: count(left.points) })].filter(Boolean).join(t('loyalty.or')) })}</p>
            )}
            {a.ends_on && <p><Badge tone="warning">{t('loyalty.endsOn', { name: a.level, date: showDates(a.ends_on) })}</Badge></p>}
            {a.expires_on && <p>{t('loyalty.expiresOn', { date: showDates(a.expires_on) })}</p>}
            {a.benefits.length > 0 && <div><p className="font-medium">{t('loyalty.benefits')}</p><ul className="list-disc pl-5">{a.benefits.map((b) => <li key={b}>{b}</li>)}</ul></div>}
            <p className="text-sm text-neutral-600">{t('loyalty.joined', { date: showDates(a.joined_on), place: a.establishment, method: t(`loyalty.methods.${a.method}`), number: a.terms_number })}</p>
          </section>
          {a.waiting && <p role="status">{t('loyalty.waiting', { points: pointsOf(a.waiting.points), reason: a.waiting.reason })}</p>}
          {canHere('loyalty_account.adjust') && a.status !== 'clos' && (a.mine ? <p>{t('loyalty.mine')}</p> : <Manage key={a.version} account={a} />)}
          <Ledger id={id} />
          <section>
            <CardTitle>{t('loyalty.steps')}</CardTitle>
            <ul className="divide-y">{a.steps.map((s, i) => <li key={i} className="py-2">{showDates(s.since)} · <strong>{s.level}</strong> · {t(`loyalty.reasons.${s.reason}`)}</li>)}</ul>
          </section>
        </>
      )}
    </CrmPage>
  )
}

function Fact({ name, value }: { name: string; value: string }) {
  return <div><dt className="text-sm text-neutral-600">{name}</dt><dd className="text-2xl font-semibold tabular-nums">{value}</dd></div>
}

function Manage({ account }: { account: Account }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<'adjust' | 'status' | 'staff' | null>(null)
  const colleagues = useHereQuery<Colleague[]>('crm/loyalty/colleagues', open === 'staff')
  const send = useOrgMutation<Account, { what: string; body: object }>(({ what, body }) => ({ path: `crm/loyalty/accounts/${account.id}/${what}`, here: true, body: { version: account.version, ...body } }))
  const toggle = (what: typeof open) => { send.reset(); setOpen(open === what ? null : what) }
  const form = { pending: send.isPending, error: send.error }
  return (
    <section className="space-y-4">
      <CardTitle>{t('loyalty.manage')}</CardTitle>
      <div className="flex flex-wrap gap-2">
        {account.status === 'actif' && !account.waiting && <Button aria-expanded={open === 'adjust'} onClick={() => toggle('adjust')}>{t('loyalty.adjust')}</Button>}
        <Button aria-expanded={open === 'status'} onClick={() => toggle('status')}>{t('loyalty.changeStatus')}</Button>
        <Button aria-expanded={open === 'staff'} onClick={() => toggle('staff')}>{t('loyalty.staff')}</Button>
      </div>
      {account.staff && <p>{t('loyalty.staffIs', { name: account.staff })}</p>}
      {open === 'adjust' && (
        <Form {...form} submit={t('loyalty.record')} onSubmit={(v) => send.mutate({ what: 'adjust', body: { points: Number(v.points), reason: v.reason } })}>
          <Field name="points" type="number" step={1} required label={t('loyalty.adjustPoints')} />
          <Field name="reason" required maxLength={300} label={t('loyalty.reason')} />
        </Form>
      )}
      {open === 'status' && (
        <Form {...form} submit={t('loyalty.record')} onSubmit={(v) => { if (v.status !== 'clos' || window.confirm(t('loyalty.closeConfirm', { count: account.balance }))) send.mutate({ what: 'status', body: v }) }}>
          <Select name="status" label={t('loyalty.newStatus')}>
            {(account.status === 'actif' ? ['suspendu', 'clos'] : ['actif', 'clos']).map((s) => <option key={s} value={s}>{t(`loyalty.moves.${s}`)}</option>)}
          </Select>
          <Field name="reason" required maxLength={300} label={t('loyalty.reason')} />
        </Form>
      )}
      {open === 'staff' && (
        <Form {...form} submit={t('loyalty.record')} onSubmit={(v) => send.mutate({ what: 'staff', body: { user_id: v.user_id || null } })}>
          <p className="text-sm text-neutral-600">{t('loyalty.staffHelp')}</p>
          <ErrorMessage error={colleagues.error} />
          <Select key={colleagues.data?.length} name="user_id" label={t('loyalty.staffWho')} defaultValue={account.staff_id ?? ''}>
            <option value="">{t('loyalty.nobody')}</option>
            {colleagues.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
        </Form>
      )}
    </section>
  )
}

function Ledger({ id }: { id: string }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<Movement>>(`crm/loyalty/accounts/${id}/movements?page=${page}`)
  return (
    <section className="space-y-3">
      <CardTitle>{t('loyalty.movements')}</CardTitle>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('loyalty.noMovement')}</p>}
      {!!list.data?.results.length && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left"><th scope="col">{t('loyalty.date')}</th><th scope="col">{t('loyalty.movement')}</th><th scope="col" className="text-right">{t('loyalty.pointsColumn')}</th></tr></thead>
            <tbody>
              {list.data.results.map((m) => (
                <tr key={m.id} className="border-t align-top">
                  <td className="py-2 pr-3 whitespace-nowrap">{showDates(m.occurred_on)}</td>
                  <td className="py-2">{t(`loyalty.kinds.${m.kind}`)}<span className="block text-xs text-neutral-600">{[m.reference, m.establishment, m.reason].filter(Boolean).join(' · ')}</span></td>
                  <td className="py-2 text-right font-medium tabular-nums">{pointsOf(m.points)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </section>
  )
}

import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount } from '@/features/socle/billing'

type Quote = components['schemas']['Quote']
type Plan = components['schemas']['RatePlan']
type RoomType = components['schemas']['RoomType']

/** Simulateur de prix : le service unique de la section 4.5, nuit par nuit. */
export function QuotePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const quote = useOrgMutation<Quote, Record<string, string>>((v) => ({
    path: 'pms/prices/quote', here: true,
    body: {
      room_type_id: v.room_type_id, plan_id: v.plan_id, arrival: v.arrival, departure: v.departure,
      adults: Number(v.adults || 1),
      children_ages: (v.children ?? '').split(',').map((s) => s.trim()).filter(Boolean).map(Number),
      extra_beds: Number(v.extra_beds || 0),
    },
  }))
  if (!establishmentId) return <AdminPage title={t('menu.pms.quote')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const q = quote.data
  return (
    <AdminPage title={t('menu.pms.quote')}>
      <Form onSubmit={quote.mutate} pending={quote.isPending} error={quote.error} submit={t('quote.compute')}>
        <Select name="room_type_id" label={t('pms.type')}>{types.data?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}</Select>
        <Select name="plan_id" label={t('tariffs.plan')}>{plans.data?.map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</Select>
        <Field name="arrival" type="date" label={t('quote.arrival')} required />
        <Field name="departure" type="date" label={t('quote.departure')} required />
        <Field name="adults" type="number" min="1" defaultValue="2" label={t('quote.adults')} />
        <Field name="children" label={t('quote.childrenAges')} placeholder="4, 9" />
        <Field name="extra_beds" type="number" min="0" defaultValue="0" label={t('quote.extraBeds')} />
      </Form>
      {q && (
        <section className="space-y-2">
          {q.violations.length > 0 && (
            <div role="alert" className="rounded border border-amber-400 bg-amber-50 p-3 text-sm">
              <p className="font-medium">{t('quote.restricted')}</p>
              <ul>{q.violations.map((v) => <li key={v}>{v}</li>)}</ul>
            </div>
          )}
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th>{t('quote.night')}</th><th>{t('tariffs.season')}</th><th>{t('quote.base')}</th><th>{t('quote.supplements')}</th>
                <th>{t('quote.discount')}</th><th>{t('taxes.totalHt')}</th><th>{t('quote.taxes')}</th><th>{t('taxes.total')}</th>
              </tr>
            </thead>
            <tbody>
              {q.nights.map((n) => (
                <tr key={n.date} className="border-t">
                  <td>{showDates(n.date)}</td><td>{n.season || '—'}</td><td>{n.base}</td><td>{n.supplements}</td><td>{n.discount}</td>
                  <td>{n.total_ht}</td><td>{n.taxes.map((x) => `${x.name} ${x.amount}`).join(', ') || '—'}</td><td>{n.total}</td>
                </tr>
              ))}
              <tr className="border-t font-medium">
                <td colSpan={5}>{t('quote.totalFor', { count: q.nights.length })}</td>
                <td>{amount(q.total_ht, q.currency)}</td><td>{amount(q.total_tax, q.currency)}</td><td>{amount(q.total, q.currency)}</td>
              </tr>
            </tbody>
          </table>
        </section>
      )}
    </AdminPage>
  )
}

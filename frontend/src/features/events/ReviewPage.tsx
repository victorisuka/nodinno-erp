import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import type { components } from '@/api/schema'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Badge } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { STATUS_TONES } from './model'

type Review = components['schemas']['EventReview']

/** Bilan : le devis, le réel et la marge (10.6). */
export function ReviewPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Review | null>(`events/bookings/${id}/review`)
  if (!establishmentId) return <AdminPage title={t('banquets.review.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  return (
    <AdminPage wide title={data ? t('banquets.review.named', { title: data.title }) : t('banquets.review.title')} back={`/banquets/dossiers/${id}`} loading={found.isPending} error={found.error}>
      {data === null && <p>{t('banquets.account.none')}</p>}
      {data && <Blocks data={data} />}
    </AdminPage>
  )
}

function Blocks({ data }: { data: Review }) {
  const { t } = useTranslation()
  const money = (value: string) => amount(value, data.currency)
  const gap = (planned: string, real: string) => {
    const value = Number(real) - Number(planned)
    return `${value > 0 ? '+' : ''}${amount(value.toFixed(2), data.currency)}`
  }
  const people: [string, number | null][] = [['quoted', data.guests_planned], ['guaranteed', data.guaranteed], ['present', data.present]]
  const { planned_margin: before, real_margin: after } = data
  // Aucune ligne chiffrée : un tiret, et non une marge nulle.
  const known = (side: typeof before, value: string) => (side?.percent === null && !Number(side.cost) ? '–' : money(value))
  const percent = (value: string | null) => (value === null ? '–' : `${value.replace('.', ',')} %`)
  return (
    <>
      <p className="flex flex-wrap items-center gap-2"><span>{data.number}</span> <Badge tone={STATUS_TONES[data.status]}>{t(`banquets.statuses.${data.status}`)}</Badge></p>
      <p className="text-sm text-neutral-600">{t(data.status === 'clos' ? 'banquets.review.frozen' : 'banquets.review.moving')}</p>
      <dl className="grid gap-4 sm:grid-cols-3">
        {people.map(([name, value]) => <div key={name} className="card"><dt className="text-sm text-neutral-600">{t(`banquets.review.${name}`)}</dt><dd className="text-xl font-semibold tabular-nums">{value ?? '–'}</dd></div>)}
      </dl>
      <ReportBlock title={t('banquets.review.amounts')} figures={3} strong={[data.groups.length]} heads={['', t('banquets.review.planned'), t('banquets.review.real'), t('banquets.review.gap')]}
        rows={[...data.groups.map((g): Cell[] => [t(`banquets.review.groups.${g.group}`), money(g.planned), money(g.real), gap(g.planned, g.real)]), [t('banquets.quote.totalHt'), money(data.planned), money(data.real), gap(data.planned, data.real)]]} />
      {before && after && (
        <ReportBlock title={t('banquets.review.margin')} figures={2} note={after.unknown > 0 ? t('banquets.review.unknown', { count: after.unknown }) : undefined} heads={['', t('banquets.review.planned'), t('banquets.review.real')]}
          rows={[[t('banquets.review.cost'), known(before, before.cost), known(after, after.cost)], [t('banquets.review.margin'), known(before, before.margin), known(after, after.margin)], [t('banquets.review.rate'), percent(before.percent), percent(after.percent)]]} />
      )}
      <ReportBlock title={t('banquets.tab.included')} figures={2} heads={['', t('banquets.review.planned'), t('banquets.review.served')]} rows={data.included.map((i): Cell[] => [i.name, i.planned, i.used])} />
    </>
  )
}

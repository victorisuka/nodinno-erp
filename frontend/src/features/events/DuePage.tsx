import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, CardTitle } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { InstalmentLine } from './DepositsCard'
import { shown, type Due } from './model'

/** E208 : options et acomptes, à venir ou dépassés. */
export function DuePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Due>('events/due')
  const title = t('menu.banquets.due')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}>
      {data && (
        <>
          <section>
            <CardTitle>{t('banquets.deposit.awaited')}</CardTitle>
            {data.instalments.length === 0 && <p>{t('banquets.deposit.noneAwaited')}</p>}
            <ul className="divide-y">
              {data.instalments.map((line) => (
                <InstalmentLine key={line.id} line={line} open>
                  <p><Link className="font-semibold underline" to={`/banquets/dossiers/${line.booking_id}`}>{line.title}</Link> <span className="text-sm text-neutral-600">{line.number} · {line.customer}</span></p>
                </InstalmentLine>
              ))}
            </ul>
          </section>
          <section>
            <CardTitle>{t('banquets.deposit.options')}</CardTitle>
            {data.options.length === 0 && <p>{t('banquets.deposit.noOption')}</p>}
            <ul className="divide-y">
              {data.options.map((row) => (
                <li key={row.id} className="space-y-1 py-3">
                  <p className="flex flex-wrap items-center gap-2">
                    <Link className="font-semibold underline" to={`/banquets/dossiers/${row.id}`}>{row.title}</Link>
                    {row.second_rank && <Badge tone="warning">{t('banquets.states.second_rang')}</Badge>}
                  </p>
                  <p className="text-sm text-neutral-600">{[row.number, row.customer, row.spaces.join(', '), row.owner].filter(Boolean).join(' · ')}</p>
                  {row.option_until && <p className="text-sm">{t('banquets.optionUntil', { date: shown(row.option_until) })}</p>}
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </AdminPage>
  )
}

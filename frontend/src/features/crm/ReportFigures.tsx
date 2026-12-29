import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CardTitle } from '@/components/ui'
import { money, share, type Campaign, type Figures } from './campaigns'

/** Ce qui est parti, remis, suivi, et ce qui ne l’a pas été (7.6). */
export function ReportFigures({ c, r, action }: { c: Campaign; r: Figures; action?: ReactNode }) {
  const { t } = useTranslation()
  const of = (count: number, whole: number) => [count.toLocaleString('fr-FR'), share(count, whole)].filter(Boolean).join(' · ')
  const figures: [string, string][] = [
    ['sent', r.sent.toLocaleString('fr-FR')], ['delivered', of(r.delivered, r.sent)], ['bounced', of(r.bounced, r.sent)],
    // Le lien d’un SMS n’est pas suivi : zéro y serait faux.
    ...(c.channel === 'email' ? [['clicks', of(r.clicks, r.delivered)] as [string, string]] : []),
    ['withdrawals', of(r.withdrawals, r.delivered)], ['complaints', of(r.complaints, r.delivered)], ['bookings', r.bookings.toLocaleString('fr-FR')],
  ]
  if (r.sms) figures.push(['sms', [r.sms.parts.toLocaleString('fr-FR'), money(r.sms.cost, r.sms.currency)].filter(Boolean).join(' · ')])
  if (r.queued) figures.push(['queued', r.queued.toLocaleString('fr-FR')])
  if (r.dropped) figures.push(['dropped', r.dropped.toLocaleString('fr-FR')])
  return (
    <section className="space-y-4">
      <CardTitle action={action}>{t('campaigns.report')}</CardTitle>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        {figures.map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{t(`campaigns.figures.${name}`)}</dt><dd className="text-xl font-semibold tabular-nums">{value}</dd></div>)}
      </dl>
      {r.skipped.length > 0 && (
        <>
          <h3 className="font-medium">{t('campaigns.skipped')}</h3>
          <ul className="text-sm">{r.skipped.map((row) => <li key={row.reason}>{t(`campaigns.reasons.${row.reason}`)} : <strong>{row.count}</strong></li>)}</ul>
        </>
      )}
      <p className="text-sm text-neutral-600">{t('campaigns.reportHelp', { code: c.code })}</p>
    </section>
  )
}

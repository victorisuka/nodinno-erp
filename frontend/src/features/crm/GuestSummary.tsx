import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'

type Use = 'chambre' | 'table' | 'evenement'

/** Résumé à l'accueil (E236), sans montant. Il se charge à côté : l'écran qui le porte n'attend pas,
 * et sans réponse il n'affiche rien. */
export function GuestSummary({ customerId, use, start, end }: { customerId: string; use?: Use; start?: string; end?: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const query = new URLSearchParams({ ...(use && { use }), ...(start && { start }), ...(end && { end }) }).toString()
  const { data } = useHereQuery<components['schemas']['ProfileSummary']>(`crm/profiles/${customerId}/summary${query && `?${query}`}`, canHere('customer_profile.view_summary'))
  if (!data) return null
  const past = [
    data.stays > 0 && t('profiles.stays', { count: data.stays }),
    data.visits > 0 && t('profiles.visits', { count: data.visits }),
    data.events > 0 && t('profiles.events', { count: data.events }),
  ].filter(Boolean)
  return (
    <aside aria-label={t('profiles.summary')} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      {data.complaint && <Badge tone="critical">{t('complaints.openHere', { number: data.complaint.number })}</Badge>}
      {data.loyalty && <Badge tone="info">{t('loyalty.badge', { level: data.loyalty.level, number: data.loyalty.number })}</Badge>}
      {data.returning && <Badge tone="good">{t('profiles.returning')}</Badge>}
      {past.length > 0 && <span>{t('profiles.already', { what: past.join(', ') })}</span>}
      {data.last_visit_on && <span>{t('profiles.lastVisitOn', { date: showDates(data.last_visit_on) })}</span>}
      {data.birthday && <Badge tone="info">{t('knowledge.birthdayOn', { date: showDates(data.birthday) })}</Badge>}
      {data.preferences.map((p) => (
        <span key={p.label}><strong>{p.label}</strong> <span className="text-neutral-600">({t(p.state === 'a_verifier' ? 'knowledge.toCheck' : `knowledge.sources.${p.source}`)})</span></span>
      ))}
      {data.elsewhere && <span>{t('profiles.elsewhere')}</span>}
      {past.length === 0 && !data.elsewhere && <span>{t('profiles.firstTime')}</span>}
      {canHere('customer_profile.view') && <Link className="underline" to={`/historique-clients/${customerId}`}>{t('profiles.open')}</Link>}
    </aside>
  )
}

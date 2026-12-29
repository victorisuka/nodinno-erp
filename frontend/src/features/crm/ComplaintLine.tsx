import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge } from '@/components/ui'
import { PRIORITY_TONES, STATUS_TONES, gap, type ComplaintRow } from './complaints'

/** L'échéance, en toutes lettres : « En retard de 2 h » (12.4). */
export function Due({ at }: { at: string }) {
  const { t } = useTranslation()
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(timer)
  }, [])
  const { late, unit, count } = gap(at, now)
  return <Badge tone={late ? 'critical' : 'neutral'}>{t(late ? 'complaints.lateBy' : 'complaints.dueIn', { gap: t(`complaints.${unit}`, { count }) })}</Badge>
}

export function ComplaintLine({ row, status = false }: { row: ComplaintRow; status?: boolean }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Link className="font-semibold underline" to={`/reclamations/${row.id}`}>{row.number}</Link>
        {row.priority !== 'normale' && <Badge tone={PRIORITY_TONES[row.priority]}>{t(`complaints.priorities.${row.priority}`)}</Badge>}
        {status && <Badge tone={STATUS_TONES[row.status]}>{t(`complaints.statuses.${row.status}`)}</Badge>}
        {row.due_at && <Due at={row.due_at} />}
      </p>
      <p className="line-clamp-2">{row.description || t('complaints.hidden')}</p>
      <p className="text-sm text-neutral-600">{[row.who, row.place, row.owner || (row.status === 'ouverte' && t('complaints.noOwner'))].filter(Boolean).join(' · ')}</p>
    </li>
  )
}

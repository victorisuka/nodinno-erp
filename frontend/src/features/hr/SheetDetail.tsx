import { useTranslation } from 'react-i18next'
import { Badge } from '@/components/ui'
import { duration } from '@/features/maintenance/model'
import { cn } from '@/lib/utils'
import { hours, type Sheet } from './model'

/** Ce qui mérite un regard, dit en mots avec la durée. */
export function SheetMarks({ row }: { row: Sheet }) {
  const { t } = useTranslation()
  const time: Partial<Record<Sheet['codes'][number], number>> = { RETARD: row.late, DEPART_ANTICIPE: row.left, DEPASSEMENT: row.extra, SANS_CRENEAU: row.extra }
  return row.codes.map((code) => (
    <Badge key={code} tone={code.endsWith('MANQUANT') || code.endsWith('MANQUANTE') || code === 'ABSENCE_SANS_DEMANDE' ? 'critical' : 'warning'}>
      {t(`hr.time.codes.${code}`)}{!!time[code] && ` ${duration(time[code] ?? 0)}`}
    </Badge>
  ))
}

/** Prévu, pointé, corrigé : l'original reste lisible à côté de sa correction. */
export function SheetEntries({ row }: { row: Sheet }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-2 text-sm">
      <p>{row.shifts.length ? t('hr.time.planned', { hours: row.shifts.map(hours).join(', '), time: duration(row.planned) }) : t('hr.time.noShift')}{row.away && ` · ${t('hr.today.states.absent')}`}</p>
      {row.entries.length === 0 && <p>{t('hr.time.noEntry')}</p>}
      <ul className="space-y-1">
        {row.entries.map((e) => (
          <li key={e.id}>
            <span className={cn(e.replaced && 'text-neutral-500 line-through')}><strong className="tabular-nums">{e.time}</strong>{e.next_day && ` ${t('hr.time.nextDay')}`} {t(`hr.time.kinds.${e.kind}`)}</span>
            {e.replaced && ` (${t('hr.time.replaced')})`}
            {e.author && ` · ${t('hr.time.by', { name: e.author, reason: e.reason })}`}
            {e.offline && ` · ${t('hr.time.offline')}`}
            {e.drift_minutes !== 0 && ` · ${t('hr.time.drift', { time: duration(Math.abs(e.drift_minutes)) })}`}
            {e.establishment && ` · ${e.establishment}`}
          </li>
        ))}
      </ul>
      {row.rest > 0 && <p>{t('hr.time.rest', { time: duration(row.rest) })}</p>}
      {row.extra > 0 && row.extra_ok !== null && <p>{t(row.extra_ok ? 'hr.time.extraKept' : 'hr.time.extraDropped', { time: duration(row.extra) })}</p>}
      {row.early > 0 && <p>{t(row.early_ok ? 'hr.time.earlyKept' : 'hr.time.earlyDropped', { time: duration(row.early) })}</p>}
      {row.note && <p>{t('hr.time.noted', { note: row.note })}</p>}
      {row.dispute_note && <p>{t('hr.time.disputed', { note: row.dispute_note })}</p>}
      {row.answer && <p>{t('hr.time.answered', { answer: row.answer, name: row.answered_by })}</p>}
      {row.validated_by && <p className="text-neutral-600">{t('hr.time.validatedBy', { name: row.validated_by })}</p>}
    </div>
  )
}

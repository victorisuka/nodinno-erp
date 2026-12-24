import { useEffect, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { imageUrl } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { useUpload } from './upload'
import { ORDER_TONES, PRIORITY_TONES, REQUEST_TONES, moment, type OrderRow, type Priority, type RequestRow } from './model'

export function PriorityBadge({ priority }: { priority: Priority }) {
  const { t } = useTranslation()
  return <Badge tone={PRIORITY_TONES[priority]}>{t(`maintenance.priorities.${priority}`)}</Badge>
}

/** Image servie par l'API : elle demande la session, donc se charge à la main. */
export function Picture({ path, alt, className, missing }: { path: string; alt: string; className?: string; /** Dit à la place d'une erreur, sans réseau. */ missing?: string }) {
  const { organisationId, establishmentId } = useOrganisation()
  const [url, setUrl] = useState('')
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    let made = ''
    let alive = true
    imageUrl(path, { organisationId, establishmentId }).then((found) => {
      made = found
      if (alive) setUrl(found)
      else URL.revokeObjectURL(found)
    }, (failure) => alive && setError(failure))
    return () => {
      alive = false
      if (made) URL.revokeObjectURL(made)
    }
  }, [path, organisationId, establishmentId])
  if (error && missing) return <p className="text-sm text-neutral-600">{missing}</p>
  if (error) return <ErrorMessage error={error} />
  return url ? <img src={url} alt={alt} className={className ?? 'max-h-56 rounded border border-neutral-200 object-cover'} /> : null
}

export function FileButton({ path, fields, label, accept = 'image/jpeg,image/png' }: { path: string; fields?: Record<string, string>; label: string; accept?: string }) {
  const send = useUpload(path, fields)
  return (
    <div className="space-y-2">
      <Field type="file" accept={accept} label={label} disabled={send.isPending} onChange={(e) => {
        const file = e.target.files?.[0]
        if (file) send.mutate(file)
        e.target.value = ''
      }} />
      <ErrorMessage error={send.error} />
    </div>
  )
}

export type Choice = { id: string; label: string }
/** Champ de recherche dans une longue liste : on tape, on choisit. Vide ou inconnu : `''`. */
export function ChoiceField({ label, choices, value, onChange, placeholder, required }: { label: string; choices: Choice[]; value: string; onChange: (id: string) => void; placeholder?: string; required?: boolean }) {
  const { t } = useTranslation()
  const list = useId()
  const [text, setText] = useState<string | null>(null)
  const chosen = choices.find((c) => c.id === value)?.label ?? ''
  const shown = text ?? chosen
  return (
    <>
      <Field label={label} list={list} value={shown} placeholder={placeholder ?? t('maintenance.typeToSearch')} autoComplete="off" required={required}
        aria-invalid={shown !== '' && !value ? true : undefined}
        onBlur={() => {
          // « 101 » suffit pour « A › 1 › 101 » quand rien d'autre n'y ressemble.
          const typed = (text ?? '').trim().toLowerCase()
          const near = typed ? choices.filter((c) => c.label.toLowerCase().includes(typed)) : []
          if (near.length === 1) { setText(null); onChange(near[0].id) }
        }}
        onChange={(e) => {
          const typed = e.target.value
          const found = choices.find((c) => c.label.toLowerCase() === typed.trim().toLowerCase())
          setText(found ? null : typed)
          onChange(found?.id ?? '')
        }} />
      <datalist id={list}>{choices.map((c) => <option key={c.id} value={c.label} />)}</datalist>
    </>
  )
}

export function RequestLine({ row }: { row: RequestRow }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <Link className="font-semibold underline" to={`/demandes-intervention/${row.id}`}>{row.description}</Link>
        <Badge tone={REQUEST_TONES[row.status]}>{t(`maintenance.requestStatuses.${row.status}`)}</Badge>
        <PriorityBadge priority={row.priority} />
        {row.is_blocking && <Badge tone="critical">{t('maintenance.blocking')}</Badge>}
        {row.late && <Badge tone="critical">{t('maintenance.late')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">
        {[row.number, row.location, row.equipment?.name, row.family, row.requested_by, moment(row.created_at)].filter(Boolean).join(' · ')}
        {row.followers > 0 && ` · ${t('maintenance.followers', { count: row.followers })}`}
      </p>
    </li>
  )
}

export function OrderLine({ row }: { row: OrderRow }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <Link className="font-semibold underline" to={`/ordres-de-travail/${row.id}`}>{row.title}</Link>
        <Badge tone={ORDER_TONES[row.status]}>{t(`maintenance.orderStatuses.${row.status}`)}</Badge>
        <PriorityBadge priority={row.priority} />
        {row.is_blocking && <Badge tone="critical">{t('maintenance.placeClosed')}</Badge>}
        {row.late && <Badge tone="critical">{t('maintenance.late')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">
        {[
          row.number,
          row.location,
          row.equipment?.name,
          row.assignee || t('maintenance.noAssignee'),
          row.status === 'en_attente' && row.resume_on ? t('maintenance.resumeOn', { date: showDates(row.resume_on) }) : row.planned_on && showDates(row.planned_on),
        ].filter(Boolean).join(' · ')}
      </p>
    </li>
  )
}

export function Pager({ page, next, onPage }: { page: number; next?: string | null; onPage: (page: number) => void }) {
  const { t } = useTranslation()
  if (page === 1 && !next) return null
  return (
    <div className="flex gap-2 print:hidden">
      <Button disabled={page === 1} onClick={() => onPage(page - 1)}>{t('common.previous')}</Button>
      <Button disabled={!next} onClick={() => onPage(page + 1)}>{t('common.next')}</Button>
    </div>
  )
}

/** Grande case à cocher, utilisable au pouce. */
export function Tick({ label, checked, onChange }: { label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return <label className="flex min-h-11 items-center gap-3"><input type="checkbox" className="size-5" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}</label>
}

export function Area({ label, ...props }: React.ComponentProps<'textarea'> & { label: string }) {
  const id = useId()
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-neutral-700">{label}</label>
      <textarea id={id} rows={3} {...props} className="control" />
    </div>
  )
}

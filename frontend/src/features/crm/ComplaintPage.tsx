import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { FileButton, Picture } from '@/features/maintenance/shared'
import { ComplaintDesk } from './ComplaintDesk'
import { ComplaintGestures } from './ComplaintGestures'
import { Due } from './ComplaintLine'
import { PRIORITY_TONES, REPLY_CHANNELS, STATUS_TONES, LIVE, type Complaint, type Options } from './complaints'
import { moment } from './model'
import { CrmPage } from './shared'

/** Dossier d'une réclamation (E249). */
export function ComplaintPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const found = useHereQuery<Complaint>(`crm/complaints/${id}`)
  const options = useHereQuery<Options>('crm/complaints/options', canHere('complaint.handle'))
  const row = found.data
  return (
    <CrmPage title={row ? t('complaints.titled', { number: row.number }) : t('menu.crm.complaints')} back="/reclamations" loading={found.isPending && !!establishmentId} error={found.error}>
      {row && (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
          <div className="space-y-6">
            <Facts row={row} />
            {row.full && <ComplaintGestures row={row} options={options.data} />}
          </div>
          <div className="space-y-6">
            {row.full && options.data && <ComplaintDesk key={row.version} row={row} options={options.data} />}
            {row.full && <Journal row={row} />}
          </div>
        </div>
      )}
    </CrmPage>
  )
}

function Facts({ row }: { row: Complaint }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const live = LIVE.includes(row.status)
  const lines: [string, string][] = [
    [t('complaints.place'), row.place],
    [t('complaints.owner'), row.owner || t('complaints.noOwner')],
    [t('complaints.category'), row.category && t(`complaints.categories.${row.category}`)],
    [t('complaints.implicated'), row.implicated],
    [t('complaints.cause'), row.cause],
    [t('complaints.repair'), row.repair_ref],
  ]
  return (
    <section className="card space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={STATUS_TONES[row.status]}>{t(`complaints.statuses.${row.status}`)}</Badge>
        <Badge tone={PRIORITY_TONES[row.priority]}>{t(`complaints.priorities.${row.priority}`)}</Badge>
        {row.due_at && <Due at={row.due_at} />}
        {live && row.escalated && <Badge tone="critical">{t('complaints.escalated')}</Badge>}
        {row.reopened > 0 && <Badge tone="warning">{t('complaints.reopened', { count: row.reopened })}</Badge>}
      </p>
      <p className="text-lg font-semibold">
        {row.customer_id && canHere('customer_profile.view') ? <Link className="underline" to={`/historique-clients/${row.customer_id}`}>{row.who || t('complaints.hidden')}</Link> : row.who || t('complaints.hidden')}
      </p>
      <p className="whitespace-pre-line">{row.description || t('complaints.hidden')}</p>
      {row.reserved && <p role="note" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{t('complaints.reservedNote')}</p>}
      <dl className="space-y-1">
        {lines.filter(([, value]) => value).map(([label, value]) => <div key={label} className="flex flex-wrap gap-x-2"><dt className="text-neutral-600">{label}</dt><dd className="font-medium">{value}</dd></div>)}
      </dl>
      <p className="text-sm text-neutral-600">{t('complaints.openedBy', { name: row.opened_by, at: moment(row.opened_at), origin: t(`complaints.origins.${row.origin}`) })}{!row.present && ` · ${t('complaints.gone')}`}</p>
      {row.photos.length > 0 && <div className="flex flex-wrap gap-3">{row.photos.map((p) => <Picture key={p} path={`crm/complaint-photos/${p}`} alt={t('complaints.photoOf', { number: row.number })} />)}</div>}
      {live && canHere('complaint.create') && row.photos.length < 5 && <FileButton path={`crm/complaints/${row.id}/photos`} label={t('complaints.addPhoto')} />}
    </section>
  )
}

/** Le journal ne se réécrit pas ; il se replie quand il devient long. */
function Journal({ row }: { row: Complaint }) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  const steps = [...row.steps].reverse()
  const detail = (step: Complaint['steps'][number]) => {
    if (step.kind === 'reponse') return REPLY_CHANNELS.some((c) => c === step.detail) ? t(`complaints.channels.${step.detail}`) : ''
    if (step.kind === 'ouverture' || step.kind === 'correction') return t(`complaints.priorities.${step.detail}`)
    if (step.kind === 'geste') return t(`complaints.gestureStatuses.${step.detail}`)
    if (step.kind === 'maintenance') return step.detail === 'resolue' ? t('complaints.repaired') : step.detail
    return step.detail && t(`complaints.details.${step.detail}`)
  }
  return (
    <section className="card space-y-3">
      <CardTitle>{t('complaints.journal')}</CardTitle>
      <ol className="divide-y">
        {(all ? steps : steps.slice(0, 8)).map((step) => (
          <li key={step.id} className="py-2">
            <p><strong>{t(`complaints.steps.${step.kind}`)}</strong> {detail(step) && <span className="text-neutral-600">({detail(step)})</span>}</p>
            {step.body && <p className="whitespace-pre-line">{step.body}</p>}
            <p className="text-sm text-neutral-600">{moment(step.at)} · {step.author || t('complaints.automatic')}</p>
          </li>
        ))}
      </ol>
      {!all && steps.length > 8 && <Button onClick={() => setAll(true)}>{t('complaints.wholeJournal', { count: steps.length })}</Button>}
    </section>
  )
}

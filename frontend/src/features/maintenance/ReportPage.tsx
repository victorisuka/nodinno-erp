import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { request } from '@/api/client'
import { Badge, Button, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { REQUEST_TONES, moment, type Options, type Request, type RequestRow } from './model'
import { shrink } from './shrink'
import { Area, ChoiceField, Tick } from './shared'

/** E181 : signaler en moins d'une minute, au téléphone. La photo passe avant le texte (13.4). */
export function ReportPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params] = useSearchParams()
  const options = useHereQuery<Options>('maintenance/requests/options')
  const [sent, setSent] = useState<Request | null>(null)
  const title = t('menu.maintenance.report')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} loading={options.isPending} error={options.error}>
      {sent ? (
        <section className="space-y-3">
          <p role="status" className="text-lg font-semibold">{t('maintenance.sent', { number: sent.number })}</p>
          <p>{t('maintenance.sentHelp')}</p>
          <div className="flex flex-wrap gap-2">
            <LinkButton variant="primary" to={`/demandes-intervention/${sent.id}`}>{t('maintenance.seeFollow')}</LinkButton>
            <Button onClick={() => setSent(null)}>{t('maintenance.reportAnother')}</Button>
          </div>
        </section>
      ) : options.data && <ReportForm key={params.get('code') ?? ''} options={options.data} code={params.get('code') ?? ''} onSent={setSent} />}
    </AdminPage>
  )
}

function ReportForm({ options, code, onSent }: { options: Options; code: string; onSent: (row: Request) => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const scanned = options.equipment.find((e) => e.code === code.toUpperCase())
  const [place, setPlace] = useState(scanned?.location_id ?? '')
  const [item, setItem] = useState(scanned?.id ?? '')
  const [family, setFamily] = useState(scanned?.family_id ?? '')
  const [description, setDescription] = useState('')
  const [blocking, setBlocking] = useState(false)
  const [danger, setDanger] = useState(false)
  const [photo, setPhoto] = useState<File | null>(null)
  // Une photo refusée après l'envoi ne doit pas créer une seconde demande.
  const [created, setCreated] = useState<Request | null>(null)
  const similar = useHereQuery<RequestRow[]>(`maintenance/requests/similar?${new URLSearchParams({ location: place, family })}`, !!place && !!family && !created)
  const save = useMutation({
    mutationFn: async () => {
      const here = { organisationId, establishmentId }
      const body = { location_id: place, equipment_id: item || null, family_id: family, description, is_blocking: blocking, danger }
      const row = created ?? await request<Request>('maintenance/requests', { method: 'POST', body, ...here })
      setCreated(row)
      if (!photo) return row
      const form = new FormData()
      form.append('file', await shrink(photo))
      return upload<Request>(`maintenance/requests/${row.id}/photos`, here, form)
    },
    onSuccess: async (row) => {
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      onSent(row)
    },
  })
  const inside = options.equipment.filter((e) => !place || e.location_id === place)
  return (
    <form className="card max-w-xl space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      {code && !scanned && <p role="alert">{t('maintenance.unknownCode', { code })}</p>}
      <ChoiceField label={t('maintenance.place')} value={place} required choices={options.locations.map((l) => ({ id: l.id, label: l.path }))} onChange={(id) => { setPlace(id); setItem('') }} />
      {inside.length > 0 && (
        <Select label={t('maintenance.equipmentOptional')} value={item} onChange={(e) => {
          const found = options.equipment.find((x) => x.id === e.target.value)
          setItem(found?.id ?? '')
          if (found) { setPlace(found.location_id); setFamily(found.family_id) }
        }}>
          <option value="">{t('maintenance.noEquipment')}</option>
          {inside.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.code})</option>)}
        </Select>
      )}
      <Select label={t('maintenance.problemType')} value={family} required onChange={(e) => setFamily(e.target.value)}>
        <option value="">{t('maintenance.choose')}</option>
        {options.families.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
      </Select>
      {!created && similar.data && similar.data.length > 0 && <Similar rows={similar.data} />}
      <Field type="file" accept="image/jpeg,image/png" capture="environment" label={t('maintenance.photo')} onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
      <p className="text-sm text-neutral-600">{t('maintenance.photoPrivacy')}</p>
      <Area label={t('maintenance.description')} value={description} maxLength={500} required onChange={(e) => setDescription(e.target.value)} />
      <div>
        <Tick label={t('maintenance.blockingAsk')} checked={blocking} onChange={setBlocking} />
        <Tick label={t('maintenance.dangerAsk')} checked={danger} onChange={setDanger} />
      </div>
      {created && <p role="status">{t('maintenance.photoMissing', { number: created.number })}</p>}
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="min-h-11 w-full sm:w-auto" disabled={save.isPending || !place || !family}>{t(created ? 'maintenance.resendPhoto' : 'maintenance.send')}</Button>
        {created && <Button onClick={() => onSent(created)}>{t('maintenance.withoutPhoto')}</Button>}
      </div>
    </form>
  )
}

/** Le même problème est déjà signalé : s'y joindre plutôt que d'en créer un second (4.1). */
function Similar({ rows }: { rows: RequestRow[] }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [joined, setJoined] = useState('')
  const join = useOrgMutation<Request, string>((id) => ({ path: `maintenance/requests/${id}/join`, here: true }), (row) => setJoined(row.id))
  return (
    <div className="space-y-3 rounded border border-amber-300 bg-amber-50 p-3">
      <p className="font-semibold">{t('maintenance.similar', { count: rows.length })}</p>
      <ul className="space-y-3">
        {rows.map((r) => (
          <li key={r.id} className="space-y-1">
            <p>{r.description} <Badge tone={REQUEST_TONES[r.status]}>{t(`maintenance.requestStatuses.${r.status}`)}</Badge></p>
            <p className="text-sm text-neutral-600">{[r.number, r.requested_by, moment(r.created_at)].filter(Boolean).join(' · ')}</p>
            {joined === r.id
              ? <p role="status">{t('maintenance.joined')} {canHere('maintenance_request.view') && <Link className="underline" to={`/demandes-intervention/${r.id}`}>{t('maintenance.seeFollow')}</Link>}</p>
              : <Button className="min-h-11" disabled={join.isPending} onClick={() => join.mutate(r.id)}>{t('maintenance.join')}</Button>}
          </li>
        ))}
      </ul>
      <ErrorMessage error={join.error} />
    </div>
  )
}

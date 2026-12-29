import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { request } from '@/api/client'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Area, Tick } from '@/features/maintenance/shared'
import { shrink } from '@/features/maintenance/shrink'
import { CustomerChooser, type Chosen } from '@/features/pms/ReservationsPages'
import { upload } from '@/features/socle/billing'
import { ORIGINS, type Complaint } from './complaints'
import { CrmPage } from './shared'

/** Transmis par l'écran d'où l'on vient, jamais dans l'adresse de la page. */
type From = { customer?: Chosen; place?: string; source_module?: 'pms' | 'pos' | 'events'; source_ref?: string } | null

/** Ouvrir un dossier en trente secondes : quoi, qui, où (12.4). */
export function NewComplaintPage() {
  const { t } = useTranslation()
  return <CrmPage title={t('complaints.new')} subtitle={t('complaints.newHelp')}><Form /></CrmPage>
}

function Form() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const from = useLocation().state as From
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const client = useQueryClient()
  const [description, setDescription] = useState('')
  const [customer, setCustomer] = useState<Chosen>(from?.customer ?? null)
  const [name, setName] = useState('')
  const [place, setPlace] = useState(from?.place ?? '')
  const [origin, setOrigin] = useState<string>('parole')
  const [absent, setAbsent] = useState(false)
  const [danger, setDanger] = useState(false)
  const [blocking, setBlocking] = useState(false)
  const [reserved, setReserved] = useState(false)
  const [photo, setPhoto] = useState<File | null>(null)
  // Une photo refusée après l'envoi ne doit pas ouvrir un second dossier.
  const [created, setCreated] = useState<Complaint | null>(null)
  const save = useMutation({
    mutationFn: async () => {
      const here = { organisationId, establishmentId }
      const body = {
        description, place, origin, danger, blocking, reserved, present: !absent,
        customer_id: customer?.id ?? null, contact_name: customer ? '' : name,
        source_module: from?.source_module ?? '', source_ref: from?.source_ref ?? '',
      }
      const row = created ?? await request<Complaint>('crm/complaints', { method: 'POST', body, ...here })
      setCreated(row)
      if (photo) {
        const form = new FormData()
        form.append('file', await shrink(photo))
        await upload(`crm/complaints/${row.id}/photos`, here, form)
      }
      return row
    },
    onSuccess: async (row) => {
      await client.invalidateQueries({ queryKey: ['org', organisationId] })
      navigate(`/reclamations/${row.id}`, { replace: true })
    },
  })
  return (
    <form className="card max-w-xl space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <Area label={t('complaints.what')} value={description} maxLength={1000} required onChange={(e) => setDescription(e.target.value)} />
      <p className="text-sm text-neutral-600">{t('complaints.whatHelp')}</p>
      {canHere('customer.view') && <CustomerChooser label={t('complaints.customer')} chosen={customer} onChoose={setCustomer} />}
      {!customer && <Field label={t(canHere('customer.view') ? 'complaints.orName' : 'complaints.name')} value={name} maxLength={100} required autoComplete="off" onChange={(e) => setName(e.target.value)} />}
      <Field label={t('complaints.where')} placeholder={t('complaints.whereExample')} value={place} maxLength={100} required autoComplete="off" onChange={(e) => setPlace(e.target.value)} />
      <div>
        <Tick label={t('complaints.danger')} checked={danger} onChange={setDanger} />
        <Tick label={t('complaints.reservedAsk')} checked={reserved} onChange={setReserved} />
        <Tick label={t('complaints.blocking')} checked={blocking} onChange={setBlocking} />
        <Tick label={t('complaints.absent')} checked={absent} onChange={setAbsent} />
      </div>
      <Select label={t('complaints.origin')} value={origin} onChange={(e) => setOrigin(e.target.value)}>
        {ORIGINS.map((o) => <option key={o} value={o}>{t(`complaints.origins.${o}`)}</option>)}
      </Select>
      <Field type="file" accept="image/jpeg,image/png" capture="environment" label={t('complaints.photo')} onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
      {created && <p role="status">{t('complaints.photoMissing', { number: created.number })}</p>}
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" className="min-h-11 w-full sm:w-auto" disabled={save.isPending}>{t(created ? 'complaints.resendPhoto' : 'complaints.open')}</Button>
        {created && <Button onClick={() => navigate(`/reclamations/${created.id}`, { replace: true })}>{t('complaints.withoutPhoto')}</Button>}
      </div>
    </form>
  )
}

import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { Options as RepairOptions } from '@/features/maintenance/model'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Area, ChoiceField, Tick } from '@/features/maintenance/shared'
import { CustomerChooser, type Chosen } from '@/features/pms/ReservationsPages'
import { CATEGORIES, LIVE, PRIORITIES, REPLY_CHANNELS, type Complaint, type Options } from './complaints'

type Act = { name: string; [key: string]: unknown }
type Way = '' | 'actions' | 'reply' | 'resolve' | 'escalate' | 'reopen' | 'assign' | 'edit' | 'maintenance'

/** Traiter le dossier : une seule chose à la fois, la prochaine utile mise en avant. */
export function ComplaintDesk({ row, options }: { row: Complaint; options: Options }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [way, setWay] = useState<Way>('')
  const act = useOrgMutation<Complaint, Act>(({ name, ...body }) => ({ path: `crm/complaints/${row.id}/${name}`, here: true, body: { version: row.version, ...body } }))
  const live = LIVE.includes(row.status)
  const acted = row.steps.some((s) => ['action', 'geste', 'maintenance'].includes(s.kind))
  const next: Way = row.status === 'repondue' ? (acted ? 'resolve' : 'actions') : 'reply'
  const ways: Way[] = !live ? ['reopen'] : [
    ...(row.owner_id ? ['reply', 'actions', 'resolve'] as const : []),
    ...(options.repairs && !row.repair_ref ? ['maintenance'] as const : []),
    'assign', 'edit',
    ...(canHere('complaint.direct') ? [] : ['escalate'] as const),
    ...(row.status === 'repondue' ? ['reopen'] as const : []),
  ]
  const shown = ways.filter((w) => w !== 'reply' || row.may_reply)
  const props = { row, options, busy: act.isPending, send: (body: Act) => act.mutate(body) }
  return (
    <section className="card space-y-4">
      <CardTitle>{t('complaints.handle')}</CardTitle>
      {live && !row.owner_id && <Button variant="primary" className="min-h-11 w-full" disabled={act.isPending} onClick={() => act.mutate({ name: 'assign' })}>{t('complaints.take')}</Button>}
      {live && row.owner_id && !row.may_reply && <p className="text-sm">{t('complaints.directorReplies')}</p>}
      {row.status === 'resolue' && <p className="text-sm">{t('complaints.closesAlone')}</p>}
      <div className="flex flex-wrap gap-2">
        {shown.map((w) => <Button key={w} aria-pressed={way === w} variant={w === next && !way && row.owner_id ? 'primary' : 'secondary'} onClick={() => setWay(way === w ? '' : w)}>{t(`complaints.ways.${w}`)}</Button>)}
        {row.status === 'resolue' && canHere('complaint.close') && <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ name: 'close' })}>{t('complaints.close')}</Button>}
      </div>
      {way === 'actions' && <TextForm {...props} name="actions" field="body" />}
      {way === 'escalate' && <TextForm {...props} name="escalate" field="reason" />}
      {way === 'reopen' && <TextForm {...props} name="reopen" field="reason" />}
      {way === 'reply' && <Reply {...props} />}
      {way === 'resolve' && <Resolve {...props} />}
      {way === 'assign' && <Assign {...props} />}
      {way === 'maintenance' && <Repair {...props} />}
      {way === 'edit' && <Edit row={row} options={options} />}
      <ErrorMessage error={act.error} />
    </section>
  )
}

type Part = { row: Complaint; options: Options; busy: boolean; send: (body: Act) => void }

function submit(run: (form: FormData) => void) {
  return (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); run(new FormData(event.currentTarget)) }
}

function TextForm({ busy, send, name, field }: Part & { name: 'actions' | 'escalate' | 'reopen'; field: 'body' | 'reason' }) {
  const { t } = useTranslation()
  return (
    <form className="space-y-3" onSubmit={submit((form) => send({ name, [field]: form.get('text') }))}>
      <Area name="text" label={t(`complaints.asks.${name}`)} required maxLength={1000} />
      <Button type="submit" variant="primary" disabled={busy}>{t('profile.save')}</Button>
    </form>
  )
}

function Reply({ busy, send }: Part) {
  const { t } = useTranslation()
  const [channel, setChannel] = useState<string>('de_vive_voix')
  return (
    <form className="space-y-3" onSubmit={submit((form) => send({ name: 'reply', channel, body: form.get('text') }))}>
      <Select label={t('complaints.channel')} value={channel} onChange={(e) => setChannel(e.target.value)}>
        {REPLY_CHANNELS.map((c) => <option key={c} value={c}>{t(`complaints.channels.${c}`)}</option>)}
      </Select>
      <Area name="text" label={t('complaints.asks.reply')} required maxLength={1000} rows={5} />
      <p className="text-sm text-neutral-600">{t(channel === 'email' ? 'complaints.emailHelp' : 'complaints.spokenHelp')}</p>
      <Button type="submit" variant="primary" disabled={busy}>{t(channel === 'email' ? 'complaints.sendEmail' : 'profile.save')}</Button>
    </form>
  )
}

function Resolve({ row, busy, send }: Part) {
  const { t } = useTranslation()
  return (
    <form className="space-y-3" onSubmit={submit((form) => send({ name: 'resolve', category: form.get('category'), cause: form.get('text') }))}>
      <p className="text-sm text-neutral-600">{t('complaints.resolveHelp')}</p>
      <Category value={row.category} required />
      <Area name="text" label={t('complaints.asks.resolve')} defaultValue={row.cause} required maxLength={500} />
      <Button type="submit" variant="primary" disabled={busy}>{t('complaints.ways.resolve')}</Button>
    </form>
  )
}

function Category({ value, required }: { value: string; required?: boolean }) {
  const { t } = useTranslation()
  return (
    <Select name="category" label={t('complaints.category')} defaultValue={value} required={required}>
      <option value="">{t('complaints.choose')}</option>
      {CATEGORIES.map((c) => <option key={c} value={c}>{t(`complaints.categories.${c}`)}</option>)}
    </Select>
  )
}

function Assign({ row, options, busy, send }: Part) {
  const { t } = useTranslation()
  const others = options.owners.filter((o) => o.id !== row.owner_id && o.id !== row.implicated_id)
  if (others.length === 0) return <p>{t('complaints.nobodyElse')}</p>
  return (
    <form className="space-y-3" onSubmit={submit((form) => send({ name: 'assign', owner_id: form.get('owner') }))}>
      <Select name="owner" label={t('complaints.owner')} required defaultValue="">
        <option value="">{t('complaints.choose')}</option>
        {others.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </Select>
      <Button type="submit" variant="primary" disabled={busy}>{t('complaints.ways.assign')}</Button>
    </form>
  )
}

function Repair({ row, busy, send }: Part) {
  const { t } = useTranslation()
  const options = useHereQuery<RepairOptions>('maintenance/requests/options')
  const [place, setPlace] = useState('')
  const [blocking, setBlocking] = useState(false)
  if (!options.data) return <ErrorMessage error={options.error} />
  return (
    <form className="space-y-3" onSubmit={submit((form) => send({ name: 'maintenance', location_id: place, family_id: form.get('family'), description: form.get('text'), blocking }))}>
      <p className="text-sm text-neutral-600">{t('complaints.repairHelp')}</p>
      <ChoiceField label={t('maintenance.place')} value={place} required choices={options.data.locations.map((l) => ({ id: l.id, label: l.path }))} onChange={setPlace} />
      <Select name="family" label={t('maintenance.problemType')} required defaultValue="">
        <option value="">{t('maintenance.choose')}</option>
        {options.data.families.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
      </Select>
      <Area name="text" label={t('maintenance.description')} required maxLength={500} placeholder={row.place} />
      <Tick label={t('maintenance.blockingAsk')} checked={blocking} onChange={setBlocking} />
      <Button type="submit" variant="primary" disabled={busy || !place}>{t('complaints.ways.maintenance')}</Button>
    </form>
  )
}

function Edit({ row, options }: { row: Complaint; options: Options }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [customer, setCustomer] = useState<Chosen>(row.customer_id ? { id: row.customer_id, name: row.who } : null)
  const [reserved, setReserved] = useState(row.reserved)
  const save = useOrgMutation<Complaint, Record<string, unknown>>((body) => ({ path: `crm/complaints/${row.id}`, method: 'PUT', here: true, body: { version: row.version, ...body } }))
  return (
    <form className="space-y-3" onSubmit={submit((form) => save.mutate({
      category: form.get('category'), place: form.get('place'), reserved, priority: reserved ? 'critique' : form.get('priority'),
      customer_id: customer?.id ?? null, contact_name: customer ? '' : form.get('contact'), implicated_id: form.get('implicated') || null,
    }))}>
      <Category value={row.category} />
      <Select name="priority" label={t('complaints.priority')} defaultValue={row.priority} disabled={reserved}>
        {PRIORITIES.map((p) => <option key={p} value={p}>{t(`complaints.priorities.${p}`)}</option>)}
      </Select>
      <Tick label={t('complaints.reservedAsk')} checked={reserved} onChange={setReserved} />
      {canHere('customer.view') ? <CustomerChooser label={t('complaints.customer')} chosen={customer} onChoose={setCustomer} /> : customer && <p>{customer.name}</p>}
      {!customer && <Field name="contact" label={t('complaints.name')} defaultValue={row.contact_name} required maxLength={100} />}
      <Field name="place" label={t('complaints.place')} defaultValue={row.place} required maxLength={100} />
      <Select name="implicated" label={t('complaints.implicated')} defaultValue={row.implicated_id ?? ''}>
        <option value="">{t('complaints.nobody')}</option>
        {options.staff.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      <p className="text-sm text-neutral-600">{t('complaints.implicatedHelp')}</p>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('profile.save')}</Button>
    </form>
  )
}

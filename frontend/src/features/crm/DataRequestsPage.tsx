import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { download } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { dayOf, type Page } from './model'
import { CrmPage, Pager } from './shared'

type Row = components['schemas']['DataRequest']
const KINDS: Row['kind'][] = ['acces', 'effacement']

/** Demandes d'accès et d'effacement, la plus pressée d'abord (11.4). */
export function DataRequestsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [status, setStatus] = useState('ouverte')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<Row>>(`crm/data-requests?${new URLSearchParams({ page: String(page), ...(status && { status }) })}`)
  return (
    <CrmPage title={t('menu.crm.requests')} subtitle={t('dataRequests.help')} loading={list.isPending && !!establishmentId} error={list.error}>
      <Select label={t('dataRequests.show')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
        <option value="">{t('common.all')}</option>
        {['ouverte', 'repondue', 'refusee'].map((s) => <option key={s} value={s}>{t(`dataRequests.statuses.${s}`)}</option>)}
      </Select>
      {list.data?.results.length === 0 && <p>{t('dataRequests.none')}</p>}
      <ul className="divide-y">{list.data?.results.map((row) => <Line key={row.id} row={row} />)}</ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </CrmPage>
  )
}

function Line({ row }: { row: Row }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const client = useQueryClient()
  const [refusing, setRefusing] = useState(false)
  const file = useMutation({
    mutationFn: () => download(`crm/data-requests/${row.id}/file`, { organisationId, establishmentId }, {}),
    onSuccess: () => client.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  const close = useOrgMutation<unknown, string>((reason) => ({ path: `crm/data-requests/${row.id}/close`, here: true, body: { refusal_reason: reason } }), () => setRefusing(false))
  const open = row.status === 'ouverte'
  const late = open && row.days_left < 0
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{t(`dataRequests.kinds.${row.kind}`)}</strong>
        {canHere('customer_profile.view') && !row.erased ? <Link className="underline" to={`/historique-clients/${row.customer_id}`}>{row.customer_name}</Link> : <span>{row.customer_name}</span>}
        <span className="text-neutral-600">{row.customer_number}</span>
        <Badge tone={late ? 'critical' : open ? 'info' : row.status === 'repondue' ? 'good' : 'neutral'}>
          {late ? t('dataRequests.late', { count: -row.days_left }) : t(`dataRequests.statuses.${row.status}`)}
        </Badge>
      </p>
      <p className="text-sm text-neutral-600">
        {t('dataRequests.dates', { received: showDates(row.received_on), due: showDates(row.due_on) })}
        {row.identity_checked_by && ` · ${t('dataRequests.checkedBy', { name: row.identity_checked_by })}`}
        {row.file_given_at && ` · ${t('dataRequests.fileOn', { date: dayOf(row.file_given_at) })}`}
        {row.closed_at && ` · ${t('dataRequests.closedOn', { date: dayOf(row.closed_at) })}`}
      </p>
      {row.refusal_reason && <p>{t('dataRequests.refusedBecause', { reason: row.refusal_reason })}</p>}
      {open && row.kind === 'effacement' && <p className="text-sm">{t('dataRequests.eraseHelp')} {canHere('customer.view') && <Link className="underline" to={`/clients/${row.customer_id}`}>{t('profiles.card')}</Link>}</p>}
      {open && (
        <div className="flex flex-wrap gap-2">
          {row.kind === 'acces' && <Button variant={row.file_given_at ? 'secondary' : 'primary'} disabled={file.isPending} onClick={() => file.mutate()}>{t('dataRequests.file')}</Button>}
          {row.kind === 'acces' && row.file_given_at && <Button variant="primary" disabled={close.isPending} onClick={() => close.mutate('')}>{t('dataRequests.answered')}</Button>}
          <Button onClick={() => setRefusing(!refusing)}>{t(refusing ? 'common.cancel' : 'dataRequests.refuse')}</Button>
        </div>
      )}
      {refusing && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); close.mutate(String(new FormData(e.currentTarget).get('reason'))) }}>
          <Field name="reason" label={t('dataRequests.reason')} required maxLength={300} />
          <Button type="submit" variant="danger" disabled={close.isPending}>{t('dataRequests.refuseConfirm')}</Button>
        </form>
      )}
      <ErrorMessage error={file.error ?? close.error} />
    </li>
  )
}

/** Sur la fiche du client : la demande s'enregistre une fois l'identité vérifiée. */
export function NewDataRequest({ customerId }: { customerId: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState(false)
  const [done, setDone] = useState(false)
  const save = useOrgMutation<Row, FormData>((form) => ({
    path: 'crm/data-requests', here: true,
    body: { customer_id: customerId, kind: form.get('kind'), received_on: form.get('received_on'), identity_checked: form.get('checked') === 'on' },
  }), () => { setOpen(false); setDone(true) })
  if (!canHere('customer_profile.export')) return null
  return (
    <section className="space-y-3">
      <CardTitle action={<Button onClick={() => { setOpen(!open); setDone(false) }}>{t(open ? 'common.cancel' : 'dataRequests.new')}</Button>}>{t('dataRequests.title')}</CardTitle>
      {!open && !done && <p className="text-sm text-neutral-600">{t('dataRequests.newHelp')}</p>}
      {done && <p role="status">{t('dataRequests.saved')} <Link className="underline" to="/demandes-donnees">{t('dataRequests.see')}</Link></p>}
      {open && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); save.mutate(new FormData(e.currentTarget)) }}>
          <Select name="kind" label={t('dataRequests.kind')}>{KINDS.map((k) => <option key={k} value={k}>{t(`dataRequests.kinds.${k}`)}</option>)}</Select>
          <Field name="received_on" type="date" label={t('dataRequests.receivedOn')} required />
          <label className="flex gap-2"><input type="checkbox" name="checked" required /> {t('dataRequests.checked')}</label>
          <ErrorMessage error={save.error} />
          <Button type="submit" variant="primary" disabled={save.isPending}>{t('dataRequests.save')}</Button>
        </form>
      )}
    </section>
  )
}

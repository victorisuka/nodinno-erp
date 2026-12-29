import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, download } from '@/features/socle/billing'
import { PURPOSES, dayOf, moment, type Page } from './model'
import { SEGMENT_TONES, sentence, type Segment } from './segments'
import { CrmPage, Pager } from './shared'
import { WhySegment } from './WhySegment'

type Member = components['schemas']['SegmentMember']

/** Un segment : sa règle en une phrase, ses clients et ses listes figées. */
export function SegmentPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const segment = useHereQuery<Segment>(`crm/segments/${id}`)
  const s = segment.data
  return (
    <CrmPage title={s?.name ?? t('menu.crm.segments')} subtitle={s && (s.establishment || t('segments.wholeGroup'))} back="/segments"
      loading={segment.isPending && !!establishmentId} error={segment.error}
      actions={s?.may_edit && <LinkButton to={`/segments/nouveau?copie=${s.id}`}>{t('segments.copy')}</LinkButton>}>
      {s && (
        <>
          <Summary s={s} />
          {s.status === 'actif' && s.may_see_people && <Members s={s} />}
          {(s.status === 'actif' || s.frozen_lists.length > 0) && <Lists s={s} />}
          {s.status === 'actif' && s.may_export && <Export s={s} />}
        </>
      )}
    </CrmPage>
  )
}

function Summary({ s }: { s: Segment }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const path = `crm/segments/${s.id}`
  const act = useOrgMutation<Segment, 'activate' | 'refresh' | 'archive'>((name) => ({ path: `${path}/${name}`, here: true }))
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', body: undefined, here: true }), () => navigate('/segments'))
  const busy = act.isPending || remove.isPending
  return (
    <section className="space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={SEGMENT_TONES[s.status]}>{t(`segments.states.${s.status}`)}</Badge>
        {s.size !== null && <strong className="text-lg tabular-nums">{t('segments.people', { count: s.size })}</strong>}
        {s.status === 'actif' && <span className="text-sm text-neutral-600">{t('segments.month', { entered: s.entered, left: s.left })}</span>}
      </p>
      <p>{sentence(s.rule, s.labels, s.currency, t)}</p>
      {s.paid && <p>{t('segments.paid', { amount: amount(s.paid.amount, s.paid.currency) })}{!s.paid.complete && <span className="block text-sm text-neutral-600">{t('segments.unconverted')}</span>}</p>}
      {s.counted_at && <p className="text-sm text-neutral-600">{t('segments.countedOn', { date: moment(s.counted_at) })}</p>}
      <p className="text-sm text-neutral-600">{t('segments.noRight')}</p>
      <div className="flex flex-wrap gap-2">
        {s.status === 'brouillon' && s.may_edit && <Button variant="primary" disabled={busy} onClick={() => act.mutate('activate')}>{t('segments.activate')}</Button>}
        {s.status === 'actif' && <Button disabled={busy} onClick={() => act.mutate('refresh')}>{t('segments.refresh')}</Button>}
        {s.status !== 'archive' && s.may_edit && <LinkButton to={`/segments/${s.id}/modifier`}>{t('segments.edit')}</LinkButton>}
        {s.status === 'actif' && s.may_edit && <Button disabled={busy} onClick={() => { if (window.confirm(t('segments.archiveConfirm'))) act.mutate('archive') }}>{t('segments.archive')}</Button>}
        {s.status === 'brouillon' && s.may_edit && <Button variant="danger" disabled={busy} onClick={() => { if (window.confirm(t('segments.deleteConfirm'))) remove.mutate() }}>{t('segments.delete')}</Button>}
      </div>
      <ErrorMessage error={act.error ?? remove.error} />
    </section>
  )
}

function Members({ s }: { s: Segment }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const [list, setList] = useState('')
  const rows = useHereQuery<Page<Member>>(`crm/segments/${s.id}/members?${new URLSearchParams({ page: String(page), ...(list && { list }) })}`)
  return (
    <section className="space-y-3">
      <CardTitle>{t('segments.members')}</CardTitle>
      {s.frozen_lists.length > 0 && (
        <Select label={t('segments.showPeople')} value={list} onChange={(e) => { setList(e.target.value); setPage(1) }}>
          <option value="">{t('segments.today')}</option>
          {s.frozen_lists.map((l) => <option key={l.id} value={l.id}>{t('segments.listOf', { name: l.name, date: dayOf(l.created_at) })}</option>)}
        </Select>
      )}
      <ErrorMessage error={rows.error} />
      {rows.data?.results.length === 0 && <p>{t('segments.empty')}</p>}
      <ul className="divide-y">
        {rows.data?.results.map((row) => (
          <li key={row.customer_id} className="space-y-1 py-2">
            <p className="flex flex-wrap justify-between gap-2">
              <span><Link className="underline" to={`/historique-clients/${row.customer_id}`}>{row.name}</Link> <span className="text-sm text-neutral-600">{row.number}</span></span>
              {row.since && <span className="text-sm text-neutral-600">{t('segments.since', { date: dayOf(row.since) })}</span>}
            </p>
            {!list && <WhySegment segmentId={s.id} customerId={row.customer_id} label={t('segments.whyOne', { name: row.name })} />}
          </li>
        ))}
      </ul>
      {rows.data && <Pager page={page} next={rows.data.next} onChange={setPage} />}
    </section>
  )
}

function Lists({ s }: { s: Segment }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const freeze = useOrgMutation<Segment, string>((name) => ({ path: `crm/segments/${s.id}/freeze`, here: true, body: { name } }), () => setOpen(false))
  const may = s.status === 'actif' && s.may_edit
  return (
    <section className="space-y-3">
      <CardTitle action={may && <Button onClick={() => setOpen(!open)}>{t(open ? 'common.cancel' : 'segments.freeze')}</Button>}>{t('segments.frozen')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('segments.freezeHelp')}</p>
      {open && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); freeze.mutate(String(new FormData(e.currentTarget).get('name'))) }}>
          <Field name="name" label={t('segments.listName')} required maxLength={80} autoComplete="off" />
          <Button type="submit" disabled={freeze.isPending}>{t('segments.freezeNow')}</Button>
        </form>
      )}
      <ErrorMessage error={freeze.error} />
      {s.frozen_lists.length === 0 && <p>{t('segments.noList')}</p>}
      <ul className="divide-y">
        {s.frozen_lists.map((l) => (
          <li key={l.id} className="flex flex-wrap justify-between gap-2 py-2">
            <strong>{l.name}</strong>
            <span className="text-sm text-neutral-600">{[t('segments.people', { count: l.size }), moment(l.created_at), l.author].filter(Boolean).join(' · ')}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Export({ s }: { s: Segment }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const file = useMutation({
    mutationFn: (form: FormData) => download(`crm/segments/${s.id}/export`, { organisationId, establishmentId }, {
      reason: form.get('reason'), purpose: form.get('purpose'), list_id: form.get('list') || null,
    }),
  })
  return (
    <section className="space-y-3">
      <CardTitle>{t('segments.export')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('segments.exportHelp')}</p>
      <form className="form-grid" onSubmit={(e) => { e.preventDefault(); file.mutate(new FormData(e.currentTarget)) }}>
        <Select name="list" label={t('segments.showPeople')}>
          <option value="">{t('segments.today')}</option>
          {s.frozen_lists.map((l) => <option key={l.id} value={l.id}>{t('segments.listOf', { name: l.name, date: dayOf(l.created_at) })}</option>)}
        </Select>
        <Select name="purpose" label={t('segments.purpose')}>{PURPOSES.map((p) => <option key={p} value={p}>{t(`preferences.purposes.${p}`)}</option>)}</Select>
        <Field name="reason" label={t('segments.reason')} required maxLength={200} autoComplete="off" />
        <Button type="submit" disabled={file.isPending}>{t('segments.exportNow')}</Button>
      </form>
      <ErrorMessage error={file.error} />
    </section>
  )
}

import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { duration } from '@/features/maintenance/model'
import { amount, download } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { PERIOD_TONES, days, missingByPlace, monthEnd, type PayrollDetail, type PayrollExport, type PayrollItem, type PayrollMissing, type PayrollPeriod, type PayrollPeriods, type PayrollPerson } from './model'
import { HrPage } from './shared'

type Quantity = Pick<PayrollItem, 'unit' | 'currency'>

/** Une valeur dans son unité ; une régularisation peut être négative. */
function useQuantity() {
  const { t } = useTranslation()
  return (row: Quantity, value: string) => {
    const number = Number(value)
    if (row.unit === 'montant') return amount(value, row.currency)
    if (row.unit === 'jours') return t('hr.payroll.days', { count: Math.abs(number), days: days(value) })
    if (row.unit === 'information') return number < 0 ? t('hr.payroll.undone') : number > 0 ? t('hr.payroll.yes') : '–'
    return `${number < 0 ? '−' : ''}${duration(Math.abs(number))}`
  }
}

/** E228 : ce qui manque, le contrôle, la clôture et l'export d'une période de paie. */
export function PayrollPage() {
  const { t } = useTranslation()
  const [chosen, setChosen] = useState('')
  const found = useHereQuery<PayrollPeriods>('hr/payroll-periods')
  const list = found.data?.periods ?? []
  const shown = list.find((p) => p.id === chosen) ?? list[0]
  return (
    <HrPage title={t('menu.hr.payroll')} subtitle={t('hr.payroll.help')} loading={found.isPending} error={found.error}>
      {found.data && (
        <>
          {found.data.can_open && <Opening key={found.data.next_starts_on} list={found.data} onOpened={() => setChosen('')} />}
          {list.length > 1 && (
            <section>
              <Select label={t('hr.payroll.period')} value={shown.id} onChange={(e) => setChosen(e.target.value)}>
                {list.map((p) => <option key={p.id} value={p.id}>{showDates(t('hr.payroll.named', { number: p.number, start: p.starts_on, end: p.ends_on }))} · {t(`hr.payroll.statuses.${p.status!}`)}</option>)}
              </Select>
            </section>
          )}
          {shown && <Detail key={shown.id} id={shown.id} entity={found.data.legal_entity} />}
        </>
      )}
    </HrPage>
  )
}

/** Les périodes se suivent : seul le premier jour de la toute première se choisit. */
function Opening({ list, onOpened }: { list: PayrollPeriods; onOpened: () => void }) {
  const { t } = useTranslation()
  const next = list.next_starts_on
  const [first, setFirst] = useState(next ?? `${list.today.slice(0, 8)}01`)
  const open = useOrgMutation<PayrollPeriod, Record<string, string>>((v) => ({ path: 'hr/payroll-periods', here: true, body: { starts_on: next ? null : first, ends_on: v.ends_on } }), onOpened)
  return (
    <section className="space-y-3">
      <CardTitle>{t(next ? 'hr.payroll.openNext' : 'hr.payroll.openFirst')}</CardTitle>
      <p className="text-sm text-neutral-600">{t(next ? 'hr.payroll.openNextHelp' : 'hr.payroll.openFirstHelp', { entity: list.legal_entity })}</p>
      <Form submit={t('hr.payroll.open')} pending={open.isPending} error={open.error} onSubmit={(v) => open.mutate(v)}>
        {next ? <p>{showDates(t('hr.payroll.startsOn', { day: next }))}</p> : <Field type="date" label={t('hr.payroll.first')} value={first} onChange={(e) => setFirst(e.target.value)} required />}
        <Field key={first} name="ends_on" type="date" label={t('hr.payroll.last')} min={first} defaultValue={first && monthEnd(first)} required />
      </Form>
    </section>
  )
}

function Detail({ id, entity }: { id: string; entity: string }) {
  const { t } = useTranslation()
  const found = useHereQuery<PayrollDetail>(`hr/payroll-periods/${id}`)
  if (found.isPending) return <Loading />
  if (!found.data) return <ErrorMessage error={found.error} />
  const { period, alerts, people } = found.data
  const live = period.status === 'ouverte' || period.status === 'en_controle'
  return (
    <>
      <Steps detail={found.data} entity={entity} />
      {live && <Missing detail={found.data} />}
      {(alerts.length > 0 || (live && found.data.rules_needed)) && (
        <section className="space-y-3">
          <CardTitle>{t('hr.payroll.alerts')}</CardTitle>
          <ul className="list-disc space-y-1 pl-5">
            {found.data.rules_needed && <li>{t('hr.payroll.rulesNeeded')}</li>}
            {alerts.map((a, i) => <li key={i}>{a.employee && <strong>{a.employee} : </strong>}{showDates(t(`hr.payroll.alertCodes.${a.code}`, { detail: a.detail }))}</li>)}
          </ul>
        </section>
      )}
      <People id={id} rows={people} live={live} />
      {!live && found.data.can_export && <Exports detail={found.data} />}
    </>
  )
}

function Steps({ detail, entity }: { detail: PayrollDetail; entity: string }) {
  const { t } = useTranslation()
  const { period, today } = detail
  const [closing, setClosing] = useState(false)
  const act = useOrgMutation<PayrollPeriod, string>((what) => ({ path: `hr/payroll-periods/${period.id}/${what}`, here: true, body: { version: period.version } }), () => setClosing(false))
  const over = today > period.ends_on
  const excused = new Set(detail.waivers.map((w) => w.employee_id))
  const left = detail.missing_items.some((m) => !excused.has(m.employee_id)) || detail.rules_needed
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone={PERIOD_TONES[period.status!]}>{t(`hr.payroll.statuses.${period.status!}`)}</Badge>}>
        {showDates(t('hr.payroll.named', { number: period.number, start: period.starts_on, end: period.ends_on }))}
      </CardTitle>
      <p className="text-sm text-neutral-600">{entity} · {t(`hr.payroll.steps.${period.status!}`)}</p>
      {period.closed_at && <p className="text-sm">{showDates(t('hr.payroll.closedBy', { name: period.closed_by, day: period.closed_at.slice(0, 10) }))}</p>}
      {period.status === 'ouverte' && (over
        ? <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate('review')}>{t('hr.payroll.review')}</Button>
        : <p>{showDates(t('hr.payroll.notOver', { day: period.ends_on }))}</p>)}
      {period.status === 'en_controle' && !closing && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" disabled={act.isPending || left} onClick={() => { act.reset(); setClosing(true) }}>{t('hr.payroll.close')}</Button>
          <Button disabled={act.isPending} onClick={() => act.mutate('reopen')}>{t('hr.payroll.reopen')}</Button>
        </div>
      )}
      {period.status === 'en_controle' && left && <p className="text-sm">{t('hr.payroll.closeWaits')}</p>}
      {closing && (
        <div className="card space-y-3">
          <p>{t('hr.payroll.closeConfirm')}</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate('close')}>{t('hr.payroll.closeForGood')}</Button>
            <Button onClick={() => setClosing(false)}>{t('common.back')}</Button>
          </div>
        </div>
      )}
      <ErrorMessage error={act.error} />
    </section>
  )
}

/** Par service, puis par personne ; passer outre demande un motif (RG-EVP-01). */
function Missing({ detail }: { detail: PayrollDetail }) {
  const { t } = useTranslation()
  const waive = useOrgMutation<void, { employee_id: string; reason: string }>((body) => ({ path: `hr/payroll-periods/${detail.period.id}/waive`, here: true, body }))
  const excused = new Map(detail.waivers.map((w) => [w.employee_id, w]))
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.payroll.missing')}</CardTitle>
      {detail.missing_items.length === 0 && <p>{t('hr.payroll.nothingMissing')}</p>}
      <ErrorMessage error={waive.error} />
      {missingByPlace(detail.missing_items).map(({ department, people }) => (
        <div key={department} className="space-y-1">
          <h3 className="font-medium">{department || t('hr.payroll.amounts')}</h3>
          <ul className="divide-y">
            {people.map((rows) => <Person key={rows[0].employee_id} rows={rows} excused={excused.get(rows[0].employee_id)} pending={waive.isPending} onWaive={(reason) => waive.mutate({ employee_id: rows[0].employee_id, reason })} />)}
          </ul>
        </div>
      ))}
    </section>
  )
}

function Person({ rows, excused, pending, onWaive }: { rows: PayrollMissing[]; excused?: PayrollDetail['waivers'][number]; pending: boolean; onWaive: (reason: string) => void }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const name = rows[0].employee
  const codes = [...new Set(rows.map((r) => r.code))]
  return (
    <li className="space-y-2 py-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p><strong>{name}</strong> {excused && <Badge>{t('hr.payroll.excused')}</Badge>}</p>
          {codes.map((code) => <p key={code} className="text-sm">{t(`hr.payroll.missingCodes.${code}`)} : {showDates(rows.filter((r) => r.code === code).map((r) => r.day).join(', '))}</p>)}
          {excused && <p className="text-sm text-neutral-600">{t('hr.payroll.excusedBy', { name: excused.author, reason: excused.reason })}</p>}
        </div>
        {excused
          ? <Button disabled={pending} aria-label={t('hr.payroll.unwaiveNamed', { name })} onClick={() => onWaive('')}>{t('hr.payroll.unwaive')}</Button>
          : <Button aria-expanded={asking} aria-label={t('hr.payroll.waiveNamed', { name })} onClick={() => setAsking(!asking)}>{t(asking ? 'common.cancel' : 'hr.payroll.waive')}</Button>}
      </div>
      {asking && !excused && (
        <div className="card">
          <Form submit={t('hr.payroll.waive')} pending={pending} error={null} onSubmit={(v) => { onWaive(v.reason); setAsking(false) }}>
            <Field name="reason" label={t('hr.payroll.waiveReason')} maxLength={300} required />
            <p className="text-sm text-neutral-600">{t('hr.payroll.waiveHelp')}</p>
          </Form>
        </div>
      )}
    </li>
  )
}

/** Contenu par personne, à côté de la période précédente. */
function People({ id, rows, live }: { id: string; rows: PayrollPerson[]; live: boolean }) {
  const { t } = useTranslation()
  const show = useQuantity()
  const [open, setOpen] = useState('')
  const [search, setSearch] = useState('')
  const wanted = rows.filter((r) => `${r.employee} ${r.number}`.toLowerCase().includes(search.trim().toLowerCase()))
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.payroll.content')}</CardTitle>
      <p className="text-sm text-neutral-600">{t(live ? 'hr.payroll.contentLive' : 'hr.payroll.contentClosed')}</p>
      {rows.length === 0 && <p>{t('hr.payroll.empty')}</p>}
      {rows.length > 8 && <Field type="search" label={t('hr.search')} value={search} onChange={(e) => setSearch(e.target.value)} />}
      {rows.length > 0 && wanted.length === 0 && <p>{t('hr.noMatch')}</p>}
      <ul className="divide-y">
        {wanted.map((row) => (
          <li key={row.employee_id} className="space-y-2 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p><strong>{row.employee}</strong> <span className="text-sm text-neutral-600">{row.number}</span> {row.lines.some((l) => l.late) && <Badge tone="info">{t('hr.payroll.late')}</Badge>}</p>
              <Button aria-expanded={open === row.employee_id} aria-label={t('hr.payroll.originOf', { name: row.employee })} onClick={() => setOpen(open === row.employee_id ? '' : row.employee_id)}>{t(open === row.employee_id ? 'common.close' : 'hr.payroll.origin')}</Button>
            </div>
            <table className="w-full max-w-2xl text-sm tabular-nums">
              <thead><tr className="text-neutral-600"><th scope="col" className="text-left font-normal">{t('hr.payroll.element')}</th><th scope="col" className="text-right font-normal">{t('hr.payroll.now')}</th><th scope="col" className="text-right font-normal">{t('hr.payroll.before')}</th></tr></thead>
              <tbody>
                {row.lines.map((l) => (
                  <tr key={l.element + l.currency}><th scope="row" className="py-0.5 pr-3 text-left font-normal">{l.label}</th><td className="text-right">{show(l, l.total)}</td><td className="pl-3 text-right text-neutral-600">{Number(l.previous) === 0 ? '–' : show(l, l.previous)}</td></tr>
                ))}
              </tbody>
            </table>
            {open === row.employee_id && <Origins id={id} employee={row.employee_id} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function Origins({ id, employee }: { id: string; employee: string }) {
  const { t } = useTranslation()
  const show = useQuantity()
  const found = useHereQuery<PayrollItem[]>(`hr/payroll-periods/${id}/items?employee=${employee}`)
  if (found.isPending) return <Loading />
  if (!found.data) return <ErrorMessage error={found.error} />
  return (
    <ul className="space-y-1 border-l-2 border-neutral-200 pl-4 text-sm">
      {found.data.map((i, n) => (
        <li key={n}>
          {showDates(i.day)} · {i.label} · {show(i, i.value)}
          <span className="text-neutral-600"> · {t(`hr.payroll.sources.${i.source}`)}{i.fact_starts_on && showDates(` · ${t('hr.payroll.regularises', { day: i.fact_starts_on })}`)}</span>
        </li>
      ))}
    </ul>
  )
}

function Exports({ detail }: { detail: PayrollDetail }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const get = useMutation({ mutationFn: (row: PayrollExport) => download(`hr/payroll-exports/${row.id}/file`, { organisationId, establishmentId }) })
  const make = useOrgMutation<PayrollExport, Record<string, string>>((v) => ({
    path: `hr/payroll-periods/${detail.period.id}/export`, here: true,
    body: { reason: v.reason, file_format: v.file_format, file_layout: v.file_layout, with_salary: v.with_salary === 'on', with_bank: v.with_bank === 'on' },
  }), (row) => get.mutate(row))
  return (
    <section className="space-y-4">
      <CardTitle>{t('hr.payroll.export')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.payroll.exportHelp')}</p>
      <Form submit={t('hr.payroll.exportNow')} pending={make.isPending} error={make.error} onSubmit={(v) => make.mutate(v)}>
        <Select name="file_format" label={t('hr.payroll.format')} defaultValue="xlsx">
          {(['xlsx', 'csv'] as const).map((f) => <option key={f} value={f}>{t(`hr.payroll.formats.${f}`)}</option>)}
        </Select>
        <Select name="file_layout" label={t('hr.payroll.layout')}>
          {(['lignes', 'colonnes'] as const).map((f) => <option key={f} value={f}>{t(`hr.payroll.layouts.${f}`)}</option>)}
        </Select>
        {detail.can_salary && <label className="flex gap-2"><input type="checkbox" name="with_salary" /> {t('hr.payroll.withSalary')}</label>}
        {detail.can_bank && <label className="flex gap-2"><input type="checkbox" name="with_bank" /> {t('hr.payroll.withBank')}</label>}
        <Field name="reason" label={t('hr.payroll.exportReason')} maxLength={300} required />
      </Form>
      <ErrorMessage error={get.error} />
      <ul className="divide-y">
        {detail.exports.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <div>
              <p><strong>{t('hr.payroll.exportNamed', { number: row.number })}</strong> · {t(`hr.payroll.formats.${row.file_format}`)} · {t(`hr.payroll.layouts.${row.file_layout}`)}</p>
              <p className="text-sm text-neutral-600">{showDates(t('hr.payroll.exportedBy', { name: row.author, day: row.created_at.slice(0, 10), reason: row.reason }))}</p>
              <p className="text-sm text-neutral-600">{row.available ? showDates(t('hr.payroll.expires', { day: row.expires_on })) : t('hr.payroll.expired')} · {t('hr.payroll.checksum', { sum: row.sha256.slice(0, 12) })}</p>
            </div>
            {row.available && <Button aria-label={t('hr.payroll.downloadNamed', { number: row.number })} disabled={get.isPending} onClick={() => get.mutate(row)}>{t('hr.payroll.download')}</Button>}
          </li>
        ))}
      </ul>
    </section>
  )
}

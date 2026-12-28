import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { showDates } from '@/lib/dates'
import { EVENT_TEAMS, dayName, hours, typedNumber, type Department, type NeedProposal, type NeedReason, type NeedSource, type Position, type StaffingRule, type StaffingRules } from './model'

const plain = (value: string | null) => (value ?? '').replace(/\.?0+$/, '').replace('.', ',')

function Why({ source, reason }: { source: NeedSource; reason: NeedReason }) {
  const { t } = useTranslation()
  const text = {
    menage: () => t('hr.staffing.why.menage', { departures: reason.departures, stayovers: reason.stayovers, points: plain(reason.points ?? null), capacity: plain(reason.capacity ?? null) }),
    reception: () => t('hr.staffing.why.reception', { arrivals: reason.arrivals, departures: reason.departures, capacity: plain(reason.capacity ?? null) }),
    couverts: () => [
      reason.outlet, t('hr.staffing.why.reserved', { count: reason.reserved ?? 0 }),
      reason.average ? t('hr.staffing.why.average', { average: plain(reason.average) }) : t('hr.staffing.why.noAverage'),
      t('hr.staffing.why.each', { capacity: plain(reason.capacity ?? null) }),
    ].filter(Boolean).join(' · '),
    evenements: () => t('hr.staffing.why.evenements', { event: reason.event, label: reason.label, count: reason.people ?? 0 }),
  }[source]()
  return <span className="block text-sm text-neutral-600">{text}</span>
}

/** Ce que les prévisions suggèrent ; le chef coche ce qu'il retient (4.2). */
export function Proposals({ department, week, onClose }: { department: string; week: string; onClose: () => void }) {
  const { t } = useTranslation()
  const [off, setOff] = useState<string[]>([])
  const found = useHereQuery<NeedProposal[]>(`hr/staffing-proposals?department=${department}&week=${week}`)
  const accept = useOrgMutation<void, string[]>((keys) => ({ path: 'hr/staffing-proposals', here: true, body: { department_id: department, week, keys } }), onClose)
  const rows = found.data?.filter((p) => p.current !== p.count) ?? []
  const kept = rows.filter((p) => !off.includes(p.key)).map((p) => p.key)
  return (
    <section ref={(node) => node?.scrollIntoView?.({ block: 'nearest' })} aria-label={t('hr.staffing.proposals')} className="space-y-3">
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{t('hr.staffing.proposals')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.staffing.proposalsHelp')}</p>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error ?? accept.error} />
      {found.data && rows.length === 0 && <p>{t(found.data.length ? 'hr.staffing.allTaken' : 'hr.staffing.noProposal')}</p>}
      <ul className="divide-y">
        {rows.map((p) => (
          <li key={p.key} className="py-3">
            <Tick label={showDates(`${dayName(p.day)} ${p.day}, ${hours(p)} : ${t('hr.staffing.people', { count: p.count })}${p.position && `, ${p.position}`}`)}
              checked={!off.includes(p.key)} onChange={(on) => setOff(on ? off.filter((k) => k !== p.key) : [...off, p.key])} />
            {p.current !== null && <Badge tone="warning">{t('hr.staffing.replaces', { count: p.current })}</Badge>}
            {p.reasons.map((r, i) => <Why key={i} source={p.source} reason={r} />)}
          </li>
        ))}
      </ul>
      {rows.length > 0 && <Button variant="primary" disabled={accept.isPending || kept.length === 0} onClick={() => accept.mutate(kept)}>{t('hr.staffing.accept', { count: kept.length })}</Button>}
    </section>
  )
}

/** Combien de travail tient dans une journée : mesuré dans l'hôtel, jamais proposé (R4). */
export function StaffingRulesConfig() {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const found = useHereQuery<StaffingRules>('hr/staffing-rules')
  const drop = useOrgMutation<void, StaffingRule>((row) => ({ path: `hr/staffing-rules/${row.id}?version=${row.version}`, method: 'DELETE', here: true }))
  const data = found.data
  const name = (r: StaffingRule) => `${r.department}, ${t(`hr.staffing.sources.${r.source}`)}`
  const toggle = (key: string) => setOpen(open === key ? '' : key)
  return (
    <section className="space-y-4">
      <CardTitle action={data && data.sources.length > 0 && <Button variant="primary" onClick={() => toggle('new')}>{t(open === 'new' ? 'common.cancel' : 'hr.staffing.newRule')}</Button>}>{t('hr.staffing.rules')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.staffing.rulesHelp')}</p>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error ?? drop.error} />
      {data?.sources.length === 0 && <p>{t('hr.staffing.noSource')}</p>}
      {data && open === 'new' && <RuleForm data={data} onDone={() => setOpen('')} />}
      {data && data.sources.length > 0 && data.rules.length === 0 && open !== 'new' && <p>{t('hr.staffing.noRule')}</p>}
      <ul className="divide-y">
        {data?.rules.map((r) => (
          <li key={r.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p><strong>{r.department}</strong> · {t(`hr.staffing.sources.${r.source}`)}{r.outlet && ` (${r.outlet})`}{r.team && ` (${t(`banquets.sheet.teams.${r.team}`)})`}</p>
                <p className="text-sm text-neutral-600">{[
                  r.starts && r.ends && hours({ starts: r.starts, ends: r.ends }), r.position,
                  r.departure_points && t('hr.staffing.pointsOf', { departure: plain(r.departure_points), stayover: plain(r.stayover_points) }),
                  r.capacity && t(`hr.staffing.capacityOf.${r.source}`, { value: plain(r.capacity) }),
                ].filter(Boolean).join(' · ')}</p>
              </div>
              <span className="flex gap-2">
                <Button aria-label={t('hr.config.editNamed', { name: name(r) })} onClick={() => toggle(r.id)}>{t(open === r.id ? 'common.cancel' : 'hr.edit')}</Button>
                <Button aria-label={t('hr.staffing.dropNamed', { name: name(r) })} disabled={drop.isPending} onClick={() => drop.mutate(r)}>{t('hr.staffing.drop')}</Button>
              </span>
            </div>
            {open === r.id && <RuleForm data={data} row={r} onDone={() => setOpen('')} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function RuleForm({ data, row, onDone }: { data: StaffingRules; row?: StaffingRule; onDone: () => void }) {
  const { t } = useTranslation()
  const [source, setSource] = useState<string>(row?.source ?? data.sources[0])
  const departments = useHereQuery<Department[]>('hr/departments')
  const positions = useHereQuery<Position[]>('hr/positions')
  const save = useOrgMutation<void, Record<string, unknown>>((body) => ({ path: row ? `hr/staffing-rules/${row.id}` : 'hr/staffing-rules', method: row ? 'PUT' : 'POST', here: true, body }), onDone)
  if (!departments.data || !positions.data) return <ErrorMessage error={departments.error ?? positions.error} />
  const number = (key: string, label: string, value?: string | null) => <Field name={key} inputMode="decimal" pattern="[0-9\s]+([.,][0-9]{1,2})?" label={t(label)} defaultValue={plain(value ?? null)} required />
  return (
    <form className="card form-grid" onSubmit={(e) => {
      e.preventDefault()
      const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
      const point = (key: string) => (v[key] ? typedNumber(v[key]) : null)
      save.mutate({
        ...(row && { version: row.version }), department_id: v.department_id, source, position_id: v.position_id || null, outlet_id: v.outlet_id || null, team: v.team ?? '',
        capacity: point('capacity'), departure_points: point('departure_points'), stayover_points: point('stayover_points'), starts: v.starts || null, ends: v.ends || null,
      })
    }}>
      <Select name="source" label={t('hr.staffing.source')} value={source} onChange={(e) => setSource(e.target.value)}>
        {data.sources.map((s) => <option key={s} value={s}>{t(`hr.staffing.sources.${s}`)}</option>)}
      </Select>
      <Select name="department_id" label={t('hr.department')} defaultValue={row?.department_id ?? ''} required>
        <option value="" disabled>{t('hr.choose')}</option>
        {departments.data.filter((d) => d.status === 'actif' || d.id === row?.department_id).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
      </Select>
      <Select name="position_id" label={t('hr.position')} defaultValue={row?.position_id ?? ''}>
        <option value="">{t('hr.planning.anyPosition')}</option>
        {positions.data.filter((p) => p.status === 'actif' || p.id === row?.position_id).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      {source === 'couverts' && (
        <Select name="outlet_id" label={t('hr.staffing.outlet')} defaultValue={row?.outlet_id ?? ''}>
          <option value="">{t('hr.staffing.allOutlets')}</option>
          {data.outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </Select>
      )}
      {source === 'evenements' ? (
        <Select name="team" label={t('banquets.sheet.team')} defaultValue={row?.team ?? ''} required>
          <option value="" disabled>{t('hr.choose')}</option>
          {EVENT_TEAMS.map((team) => <option key={team} value={team}>{t(`banquets.sheet.teams.${team}`)}</option>)}
        </Select>
      ) : (
        <>
          <Field name="starts" type="time" label={t('hr.planning.starts')} defaultValue={row?.starts ?? ''} required />
          <Field name="ends" type="time" label={t('hr.planning.ends')} defaultValue={row?.ends ?? ''} required />
          {source === 'menage' && number('departure_points', 'hr.staffing.departurePoints', row?.departure_points)}
          {source === 'menage' && number('stayover_points', 'hr.staffing.stayoverPoints', row?.stayover_points)}
          {number('capacity', `hr.staffing.capacity.${source}`, row?.capacity)}
        </>
      )}
      <div className="col-span-full space-y-3">
        <p className="text-sm text-neutral-600">{t(`hr.staffing.help.${source}`)}</p>
        <ErrorMessage error={save.error} />
        <Button type="submit" variant="primary" disabled={save.isPending}>{t('hr.save')}</Button>
      </div>
    </form>
  )
}

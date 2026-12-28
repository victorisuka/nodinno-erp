import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { Area } from '@/features/maintenance/shared'
import { LIVE, TEAMS, useBookingAct, type Sheet, type SheetDraft, type SheetItem } from './sheet'
import { SheetEntries } from './SheetEntries'

type Row = { id: number; key: string | null; kind: SheetItem['kind']; team: string; starts_at: string; ends_at: string; label: string; guests: string }
const KINDS: SheetItem['kind'][] = ['allergie', 'personnel', 'consigne', 'etape']
const rowsOf = (draft: SheetDraft): Row[] =>
  draft.items.map((i, id) => ({ id, key: i.key, kind: i.kind, team: i.team, starts_at: i.starts_at ?? '', ends_at: i.ends_at ?? '', label: i.label, guests: i.guests === null ? '' : String(i.guests) }))

/** Brouillon de la version suivante : le déroulé, les consignes et les allergies s'y écrivent. */
export function SheetEditor({ data, draft }: { data: Sheet; draft: SheetDraft }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState(() => rowsOf(draft))
  const [dirty, setDirty] = useState(false)
  const act = useBookingAct<Sheet>(data.booking_id)
  const change = (next: Row[]) => { setRows(next); setDirty(true) }
  const set = (id: number, values: Partial<Row>) => change(rows.map((r) => (r.id === id ? { ...r, ...values } : r)))
  const add = (kind: Row['kind']) => change([...rows, { id: Math.max(-1, ...rows.map((r) => r.id)) + 1, key: null, kind, team: '', ends_at: '', starts_at: kind === 'etape' || kind === 'personnel' ? (rows.findLast((r) => r.kind === kind)?.starts_at ?? `${data.starts_on}T18:00`) : '', label: '', guests: '' }])
  const items = rows.map((r) => ({ key: r.key, kind: r.kind, team: r.team, starts_at: r.starts_at || null, ends_at: r.ends_at || null, label: r.label, guests: r.guests ? Number(r.guests) : null }))
  const live = LIVE(data.status)
  return (
    <section className="space-y-5">
      <CardTitle action={<Button disabled={act.isPending} onClick={() => act.mutate({ path: `/sheet?version=${draft.version}`, method: 'DELETE' })}>{t('banquets.sheet.discard')}</Button>}>{t('banquets.sheet.draft', { number: draft.number })}</CardTitle>
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); act.mutate({ path: '/sheet', method: 'PUT', body: { version: draft.version, items } }) }}>
        {KINDS.map((kind) => (
          <fieldset key={kind} className="space-y-3">
            <legend className="font-semibold">{t(`banquets.sheet.kinds.${kind}`)}</legend>
            <p className="text-sm text-neutral-600">{t(`banquets.sheet.help.${kind}`, { count: data.allergy_days })}</p>
            {rows.filter((r) => r.kind === kind).map((row, i) => {
              const named = (key: string) => t('banquets.sheet.rowField', { field: t(key), kind: t(`banquets.sheet.one.${kind}`), rank: i + 1 })
              return (
                <div key={row.id} className="flex flex-wrap items-end gap-3 border-b border-neutral-200 pb-3">
                  {(kind === 'etape' || kind === 'personnel') && <Field type="datetime-local" label={named('banquets.sheet.at')} value={row.starts_at} required onChange={(e) => set(row.id, { starts_at: e.target.value })} />}
                  {kind === 'personnel' && <Field type="datetime-local" label={named('banquets.sheet.until')} value={row.ends_at} min={row.starts_at} required onChange={(e) => set(row.id, { ends_at: e.target.value })} />}
                  {(kind === 'allergie' || kind === 'personnel') && <Field type="number" min={1} label={named('banquets.guests')} value={row.guests} required onChange={(e) => set(row.id, { guests: e.target.value })} />}
                  <div className="min-w-64 grow">
                    {kind === 'consigne'
                      ? <Area label={named('banquets.sheet.text')} rows={2} maxLength={500} value={row.label} required onChange={(e) => set(row.id, { label: e.target.value })} />
                      : <Field label={named('banquets.sheet.text')} maxLength={500} value={row.label} required onChange={(e) => set(row.id, { label: e.target.value })} />}
                  </div>
                  {kind !== 'allergie' && (
                    <Select label={named('banquets.sheet.team')} value={row.team} required={kind === 'personnel'} onChange={(e) => set(row.id, { team: e.target.value })}>
                      <option value="">{t(kind === 'personnel' ? 'hr.choose' : 'banquets.sheet.allTeams')}</option>
                      {TEAMS.map((team) => <option key={team} value={team}>{t(`banquets.sheet.teams.${team}`)}</option>)}
                    </Select>
                  )}
                  <Button aria-label={t('banquets.removeNamed', { name: row.label || t(`banquets.sheet.one.${kind}`) })} onClick={() => change(rows.filter((r) => r.id !== row.id))}>{t('banquets.remove')}</Button>
                </div>
              )
            })}
            <Button onClick={() => add(kind)}>{t(`banquets.sheet.add.${kind}`)}</Button>
          </fieldset>
        ))}
        <ErrorMessage error={act.error} />
        <Button type="submit" disabled={act.isPending || !dirty}>{t('banquets.sheet.save')}</Button>
      </form>
      <details>
        <summary className="cursor-pointer font-semibold">{t('banquets.sheet.facts')}</summary>
        <p className="py-2 text-sm text-neutral-600">{t('banquets.sheet.factsHelp')}</p>
        {draft.facts.filter((p) => p.entries.length > 0).map((p) => (
          <div key={p.team} className="space-y-2 border-t py-3"><h3 className="font-semibold">{t(`banquets.sheet.teams.${p.team}`)}</h3><SheetEntries bookingId={data.booking_id} entries={p.entries} /></div>
        ))}
      </details>
      <div className="space-y-2">
        <p>{draft.teams.length > 0 ? t('banquets.sheet.willTell', { teams: draft.teams.map((team) => t(`banquets.sheet.teams.${team}`)).join(', ') }) : t('banquets.sheet.nothingNew')}</p>
        {!live && <p className="text-sm text-neutral-600">{t('banquets.sheet.confirmFirst')}</p>}
        {dirty && <p className="text-sm text-amber-800">{t('banquets.sheet.saveFirst')}</p>}
        <Button variant="primary" disabled={act.isPending || dirty || !live || draft.teams.length === 0} onClick={() => act.mutate({ path: '/sheet/publish', body: { version: draft.version } })}>{t('banquets.sheet.publish', { number: draft.number })}</Button>
        <p className="text-sm text-neutral-600">{t('banquets.sheet.frozen')}</p>
      </div>
    </section>
  )
}

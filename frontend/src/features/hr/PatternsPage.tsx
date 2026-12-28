import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { hours, type Pattern } from './model'
import { HrPage } from './shared'

/** E221 : horaires types de l'établissement. Aucun n'est fourni d'avance. */
export function PatternsPage() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const list = useHereQuery<Pattern[]>('hr/shift-patterns')
  const archive = useOrgMutation<Pattern, Pattern>((p) => ({ path: `hr/shift-patterns/${p.id}`, method: 'PATCH', here: true, body: { version: p.version, name: p.name, letter: p.letter, segments: p.segments, archived: p.status === 'actif' } }))
  const toggle = (id: string) => setEditing(editing === id ? '' : id)
  return (
    <HrPage title={t('menu.hr.patterns')} subtitle={t('hr.patterns.help')} loading={list.isPending} error={list.error}
      actions={<Button variant="primary" onClick={() => toggle('new')}>{t(editing === 'new' ? 'common.cancel' : 'hr.patterns.new')}</Button>}>
      {editing === 'new' && <section><PatternForm onDone={() => setEditing('')} /></section>}
      <section className="space-y-3">
        <ErrorMessage error={archive.error} />
        {list.data?.length === 0 && <p>{t('hr.patterns.none')}</p>}
        <ul className="divide-y">
          {list.data?.map((p) => (
            <li key={p.id} className="space-y-3 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p><strong>{p.letter}</strong> · {p.name} {p.status === 'archive' && <Badge>{t('hr.config.archived')}</Badge>}</p>
                  <p className="text-sm text-neutral-600">{p.segments.map((s) => `${hours(s)}${s.break_minutes ? ` (${t('hr.patterns.pause', { count: s.break_minutes })})` : ''}`).join(', ')}</p>
                </div>
                <span className="flex gap-2">
                  {p.status === 'actif' && <Button aria-label={t('hr.config.editNamed', { name: p.name })} onClick={() => toggle(p.id)}>{t(editing === p.id ? 'common.cancel' : 'hr.edit')}</Button>}
                  <Button aria-label={t(p.status === 'actif' ? 'hr.config.archiveNamed' : 'hr.config.reactivateNamed', { name: p.name })} disabled={archive.isPending} onClick={() => archive.mutate(p)}>{t(p.status === 'actif' ? 'hr.config.archive' : 'hr.config.reactivate')}</Button>
                </span>
              </div>
              {editing === p.id && <div className="card"><PatternForm pattern={p} onDone={() => setEditing('')} /></div>}
            </li>
          ))}
        </ul>
      </section>
    </HrPage>
  )
}

const blank = { starts: '', ends: '', break_minutes: 0 }

function PatternForm({ pattern, onDone }: { pattern?: Pattern; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(pattern?.name ?? '')
  const [letter, setLetter] = useState(pattern?.letter ?? '')
  const [parts, setParts] = useState(() => (pattern?.segments ?? [blank]).map((s) => ({ starts: s.starts, ends: s.ends, break_minutes: s.break_minutes ?? 0 })))
  const save = useOrgMutation<Pattern>(() => ({
    path: pattern ? `hr/shift-patterns/${pattern.id}` : 'hr/shift-patterns', method: pattern ? 'PATCH' : 'POST', here: true,
    body: { name, letter, segments: parts, ...(pattern && { version: pattern.version }) },
  }), onDone)
  const change = (index: number, part: Partial<typeof blank>) => setParts(parts.map((p, i) => (i === index ? { ...p, ...part } : p)))
  return (
    <form aria-label={t('hr.patterns.new')} className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="flex flex-wrap gap-3">
        <Field label={t('hr.config.name')} required maxLength={40} value={name} onChange={(e) => setName(e.target.value)} />
        <Field label={t('hr.patterns.letter')} required maxLength={3} value={letter} onChange={(e) => setLetter(e.target.value)} />
      </div>
      {parts.map((p, i) => (
        <fieldset key={i} className="flex flex-wrap items-end gap-3">
          {parts.length > 1 && <legend className="mb-1 text-sm font-semibold">{t(i === 0 ? 'hr.patterns.first' : 'hr.patterns.second')}</legend>}
          <Field type="time" label={t('hr.planning.starts')} required value={p.starts} onChange={(e) => change(i, { starts: e.target.value })} />
          <Field type="time" label={t('hr.planning.ends')} required value={p.ends} onChange={(e) => change(i, { ends: e.target.value })} />
          <Field type="number" label={t('hr.planning.break')} min={0} max={720} value={p.break_minutes} onChange={(e) => change(i, { break_minutes: Number(e.target.value) })} />
        </fieldset>
      ))}
      <Button onClick={() => setParts(parts.length > 1 ? parts.slice(0, 1) : [...parts, blank])}>{t(parts.length > 1 ? 'hr.patterns.whole' : 'hr.patterns.split')}</Button>
      {pattern && <p className="text-sm text-neutral-600">{t('hr.patterns.editHelp')}</p>}
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending}>{t('hr.save')}</Button>
    </form>
  )
}

import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import type { ExportTemplate, ExportTemplateInput, ExportTemplates } from './model'

const DELIMITERS = ['point_virgule', 'virgule', 'tabulation', 'barre'] as const
const DATES = ['JJ/MM/AAAA', 'AAAAMMJJ', 'JJMMAA', 'AAAA-MM-JJ'] as const

/** Modèles de colonnes : ce que l'autre logiciel comptable sait lire. */
export function Templates({ data }: { data: ExportTemplates }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<string | null>(null)
  const remove = useOrgMutation<unknown, string>((id) => ({ path: `accounting/export-templates/${id}`, method: 'DELETE', here: true }))
  return (
    <section className="space-y-3">
      <CardTitle action={<Button onClick={() => setOpen(open === 'new' ? null : 'new')}>{t('accounting.exports.addTemplate')}</Button>}>{t('accounting.exports.templates')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.exports.templatesHelp')}</p>
      {open === 'new' && <Editor initial={data.starter} fields={data.fields_known} onDone={() => setOpen(null)} />}
      <ErrorMessage error={remove.error} />
      <ul className="divide-y">
        {data.rows.map((r) => (
          <li key={r.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p><strong>{r.name}</strong> <span className="text-sm text-neutral-600">{t('accounting.exports.columnCount', { count: r.columns.length })}</span></p>
              <div className="flex gap-2">
                <Button aria-label={t('accounting.party.editNamed', { name: r.name })} onClick={() => setOpen(open === r.id ? null : r.id)}>{t('accounting.edit')}</Button>
                <Button disabled={remove.isPending} aria-label={t('accounting.entry.removeNamed', { name: r.name })} onClick={() => { if (window.confirm(t('accounting.exports.removeConfirm', { name: r.name }))) remove.mutate(r.id) }}>{t('accounting.entry.remove')}</Button>
              </div>
            </div>
            {open === r.id && <Editor key={r.version} row={r} initial={r} fields={data.fields_known} onDone={() => setOpen(null)} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function Editor({ row, initial, fields, onDone }: { row?: ExportTemplate; initial: ExportTemplate | ExportTemplateInput; fields: string[]; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(initial.name)
  const [columns, setColumns] = useState(initial.columns.map((c) => ({ title: c.title, field: c.field as string })))
  const [delimiter, setDelimiter] = useState<string>(initial.delimiter ?? 'point_virgule')
  const [date, setDate] = useState<string>(initial.date_format ?? 'JJ/MM/AAAA')
  const [comma, setComma] = useState(initial.decimal_comma ?? true)
  const [titles, setTitles] = useState(initial.with_titles ?? true)
  const save = useOrgMutation<unknown, unknown>((body) => ({ path: row ? `accounting/export-templates/${row.id}` : 'accounting/export-templates', method: row ? 'PATCH' : 'POST', here: true, body }), onDone)
  const change = (i: number, part: Partial<(typeof columns)[number]>) => setColumns(columns.map((c, k) => (k === i ? { ...c, ...part } : c)))
  function move(i: number, by: number) {
    const next = [...columns]
    ;[next[i], next[i + by]] = [next[i + by], next[i]]
    setColumns(next)
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate({ name, columns, delimiter, decimal_comma: comma, date_format: date, with_titles: titles, ...(row ? { version: row.version } : {}) })
  }
  return (
    <form className="space-y-4" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label={t('accounting.exports.templateName')} value={name} maxLength={100} onChange={(e) => setName(e.target.value)} required />
        <Select label={t('accounting.exports.delimiter')} value={delimiter} onChange={(e) => setDelimiter(e.target.value)}>
          {DELIMITERS.map((d) => <option key={d} value={d}>{t(`accounting.exports.delimiters.${d}`)}</option>)}
        </Select>
        <Select label={t('accounting.exports.dates')} value={date} onChange={(e) => setDate(e.target.value)}>
          {DATES.map((d) => <option key={d} value={d}>{d}</option>)}
        </Select>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        <label className="flex gap-2"><input type="checkbox" checked={comma} onChange={(e) => setComma(e.target.checked)} /> {t('accounting.exports.comma')}</label>
        <label className="flex gap-2"><input type="checkbox" checked={titles} onChange={(e) => setTitles(e.target.checked)} /> {t('accounting.exports.titles')}</label>
      </div>
      <ol className="space-y-2">
        {columns.map((c, i) => (
          <li key={i} className="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]">
            <Field label={t('accounting.exports.columnTitle', { rank: i + 1 })} value={c.title} maxLength={60} onChange={(e) => change(i, { title: e.target.value })} required />
            <Select label={t('accounting.exports.columnField', { rank: i + 1 })} value={c.field} onChange={(e) => change(i, { field: e.target.value })}>
              {fields.map((f) => <option key={f} value={f}>{t(`accounting.exports.fields.${f}`)}</option>)}
            </Select>
            <span className="flex gap-2">
              <Button disabled={i === 0} aria-label={t('accounting.exports.up', { rank: i + 1 })} onClick={() => move(i, -1)}>↑</Button>
              <Button disabled={i === columns.length - 1} aria-label={t('accounting.exports.down', { rank: i + 1 })} onClick={() => move(i, 1)}>↓</Button>
              <Button disabled={columns.length === 1} aria-label={t('accounting.exports.removeColumn', { rank: i + 1 })} onClick={() => setColumns(columns.filter((_, k) => k !== i))}>{t('accounting.entry.remove')}</Button>
            </span>
          </li>
        ))}
      </ol>
      <Button onClick={() => setColumns([...columns, { title: '', field: fields[0] }])}>{t('accounting.exports.addColumn')}</Button>
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending}>{t('accounting.save')}</Button>
    </form>
  )
}

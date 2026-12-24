import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { decimalsOf, figure, useYears, type Annexes, type Range, type YearNote } from './model'
import { DownloadButton } from './shared'

/** Flux de trésorerie et notes annexes d'un exercice, pour toute la société (13.1). */
export function YearAnnexes({ notes, range }: { notes: boolean; range: Range }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const years = useYears()
  const id = years.data?.find((y) => y.id === range.params.get('exercice'))?.id ?? years.data?.find((y) => y.starts_on <= range.end && y.ends_on >= range.end)?.id ?? years.data?.[0]?.id
  const found = useHereQuery<Annexes>(`accounting/fiscal-years/${id}/annexes`, !!id)
  if (years.error ?? found.error) return <ErrorMessage error={years.error ?? found.error} />
  if (years.data?.length === 0) return <p>{t('accounting.period.none')}</p>
  if (!years.data || !found.data) return <Loading />
  const data = found.data
  return (
    <>
      <Select label={t('accounting.closing.year')} value={id} onChange={(e) => range.change('exercice', e.target.value)}>
        {years.data.map((y) => <option key={y.id} value={y.id}>{y.ends_on.slice(0, 4)}</option>)}
      </Select>
      <section className="space-y-2 text-sm">
        <p className="flex flex-wrap items-center gap-2">
          <Badge tone={data.definitive ? 'good' : 'warning'}>{t(data.definitive ? 'accounting.statement.final' : 'accounting.statement.provisional')}</Badge>
          {showDates(t('accounting.annexes.facts', { start: data.starts_on, end: data.ends_on, currency: data.currency }))}
        </p>
        {data.problems.map((p) => <p key={p.code} role="alert" className="flex flex-wrap items-center gap-2"><Badge tone="critical">{t('accounting.checks.blocking')}</Badge> {t(`accounting.annexes.problems.${p.code}`, { detail: p.detail })}</p>)}
      </section>
      {notes ? data.notes.map((n) => <Note key={n.code} note={n} id={id!} editable={!data.definitive && canHere('journal_entry.create')} />) : <Flows data={data} />}
      {canHere('accounting_report.export') && <DownloadButton path={`accounting/fiscal-years/${id}/books/flux-et-notes`} label={t('accounting.annexes.pdf')} />}
    </>
  )
}

const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'

function Flows({ data }: { data: Annexes }) {
  const { t } = useTranslation()
  const [opened, setOpened] = useState<string | null>(null)
  const decimals = decimalsOf(data.flows[0].amount)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.statement.views.flux')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.annexes.flowsHelp')}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left"><th className="py-2 pr-3">{t('accounting.statement.item')}</th><th className="px-2 py-2 text-right">{t('accounting.statement.columns.amount')}</th><th className="px-2 py-2 text-right">{t('accounting.statement.columns.previous')}</th></tr></thead>
          <tbody>
            {data.flows.map((row) => (
              <Fragment key={row.code}>
                <tr className={`border-t ${row.kind === 'poste' ? '' : 'bg-neutral-50 font-semibold'}`}>
                  <td className="min-w-48 py-2 pr-3">
                    {row.accounts.length > 0
                      ? <button type="button" className="text-left underline" aria-expanded={opened === row.code} onClick={() => setOpened(opened === row.code ? null : row.code)}>{row.code} {row.label}</button>
                      : <>{row.code} {row.label}</>}
                  </td>
                  <td className={cell}>{figure(row.amount, decimals)}</td>
                  <td className={cell}>{figure(row.previous ?? '0', decimals)}</td>
                </tr>
                {opened === row.code && row.accounts.map((a) => (
                  <tr key={a.number}>
                    <td className="py-2 pl-6 pr-3"><Link className="tabular-nums underline" to={`/grand-livre/${a.account_id}?start=${data.kept_from}&end=${data.ends_on}`}>{a.number}</Link> {a.label}</td>
                    <td className={cell}>{figure(a.amount, decimals)}</td>
                    <td />
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Note({ note, id, editable }: { note: YearNote; id: string; editable: boolean }) {
  const { t } = useTranslation()
  const [text, setText] = useState<string | null>(null)
  const save = useOrgMutation<Annexes, string>((value) => ({ path: `accounting/fiscal-years/${id}/notes/${note.code}`, method: 'PUT', here: true, body: { text: value } }), () => setText(null))
  const title = t('accounting.annexes.note', { number: note.number, label: note.label })
  const decimals = decimalsOf(note.rows[0]?.amounts[0] ?? '0.00')
  return (
    <section className="space-y-3">
      <CardTitle action={editable && text === null && <Button aria-label={t('accounting.annexes.editNamed', { name: title })} onClick={() => setText(note.text)}>{t(note.text ? 'accounting.edit' : 'accounting.annexes.write')}</Button>}>{title}</CardTitle>
      {note.rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left"><th className="py-2 pr-3">{t('accounting.entry.account')}</th>{note.head.map((h) => <th key={h} className="px-2 py-2 text-right">{h}</th>)}</tr></thead>
            <tbody>
              {note.rows.map((r) => <tr key={r.number + r.label} className="border-t"><td className="min-w-40 py-2 pr-3">{r.number} {r.label}</td>{r.amounts.map((a, i) => <td key={i} className={cell}>{figure(a ?? '0', decimals)}</td>)}</tr>)}
              <tr className="border-t bg-neutral-50 font-semibold"><td className="py-2 pr-3">{t('accounting.closing.total')}</td>{note.total.map((a, i) => <td key={i} className={cell}>{figure(a ?? '0', decimals)}</td>)}</tr>
            </tbody>
          </table>
        </div>
      )}
      {text !== null ? (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(text) }}>
          <label className="block space-y-1 text-sm">
            <span className="font-medium">{t('accounting.annexes.text')}</span>
            <textarea className="min-h-32 w-full rounded border border-neutral-300 p-2" maxLength={8000} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <ErrorMessage error={save.error} />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={save.isPending}>{t('accounting.save')}</Button>
            <Button onClick={() => setText(null)}>{t('common.cancel')}</Button>
          </div>
        </form>
      ) : note.text ? <p className="whitespace-pre-line text-sm">{note.text}</p> : note.rows.length === 0 && <p className="text-sm text-neutral-600">{t(note.kind === 'texte' ? 'accounting.annexes.empty' : 'accounting.annexes.nothing')}</p>}
    </section>
  )
}

import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount, download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { EntryEditor } from './EntryEditor'
import { emptyDraft, fromEntry, keep, restore, type Draft } from './draft'
import { ENTRY_TONES, decimalsOf, figure, isDraft, useAccounts, useDepartments, useEntrySetup, useJournals, type Entry } from './model'
import { ReclassForm } from './ReclassForm'
import { LedgerFrame } from './shared'

/** Ce que la grille propose : comptes, journaux, services, établissements et devises. */
function useEditorData() {
  const setup = useEntrySetup()
  const accounts = useAccounts()
  const journals = useJournals()
  const departments = useDepartments()
  const all = [setup, accounts, journals, departments]
  const ready = setup.data && accounts.data && journals.data && departments.data
  return {
    loading: all.some((q) => q.isPending),
    error: all.find((q) => q.error)?.error,
    data: ready ? { setup: setup.data, accounts: accounts.data, journals: journals.data, departments: departments.data } : null,
  }
}

/** Nouvelle écriture ; `state.copy` porte celle qu'on duplique. */
export function NewEntryPage() {
  const { t } = useTranslation()
  const { organisationId, establishmentId, membershipId } = useOrganisation()
  const navigate = useNavigate()
  const copy = (useLocation().state as { copy?: Draft } | null)?.copy
  const editor = useEditorData()
  const key = `nodinno.entry.${organisationId}.${establishmentId}.${membershipId}`
  const [kept, setKept] = useState(() => (copy ? null : restore(key)))
  const [round, setRound] = useState(0)
  const save = useOrgMutation<Entry, unknown>((body) => ({ path: 'accounting/entries', here: true, body }), (entry) => {
    keep(key, null)
    navigate(`/ecritures/${entry.id}`, { replace: true })
  })
  return (
    <LedgerFrame title={t('accounting.entry.new')} loading={!!establishmentId && editor.loading} error={editor.error}>
      {() => editor.data && (!editor.data.setup.active ? <p>{t('accounting.entry.inactive')}</p> : (
        <>
          {kept && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-brand-200 bg-brand-50 p-3 text-sm">
              <p role="status">{t('accounting.entry.restored')}</p>
              <Button onClick={() => { keep(key, null); setKept(null); setRound(round + 1) }}>{t('accounting.entry.startOver')}</Button>
            </div>
          )}
          <EntryEditor key={round} {...editor.data} pending={save.isPending} error={save.error} submit={t('accounting.entry.save')}
            initial={kept ?? (copy ? { ...copy, entryDate: editor.data.setup.today, documentDate: editor.data.setup.today } : emptyDraft(editor.data.setup, editor.data.journals))}
            onChange={(draft) => keep(key, draft)} onSubmit={save.mutate} />
        </>
      ))}
    </LedgerFrame>
  )
}

/** E158 : une écriture, ses lignes, ses justificatifs et ce qu'on peut en faire. */
export function EntryDetailPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const entry = useHereQuery<Entry>(`accounting/entries/${id}`)
  const [mode, setMode] = useState<'edit' | 'correct' | null>(null)
  const data = entry.data
  const typed = data && (data.origin === 'manuelle' || data.origin === 'exacte')
  return (
    <LedgerFrame title={data ? data.reference : t('accounting.entry.one')} loading={entry.isPending} error={entry.error}
      actions={data && !mode && (
        <>
          {canHere('journal_entry.create') && data.origin !== 'negatif' && data.origin !== 'ouverture' && data.origin !== 'cloture' && <Button onClick={() => navigate('/ecritures/nouvelle', { state: { copy: fromEntry(data) } })}>{t('accounting.entry.duplicate')}</Button>}
          {isDraft(data) && typed && canHere('journal_entry.edit') && <Button onClick={() => setMode('edit')}>{t('accounting.edit')}</Button>}
          {data.status === 'validee' && data.origin !== 'negatif' && data.origin !== 'cloture' && canHere('journal_entry.correct') && <Button onClick={() => setMode('correct')}>{t('accounting.entry.correct')}</Button>}
        </>
      )}>
      {() => data && (
        <>
          <p><Link className="text-sm underline" to="/ecritures">{t('accounting.entry.backToList')}</Link></p>
          {mode === 'edit' && isDraft(data) ? <EditPanel key={data.version} entry={data} onDone={() => setMode(null)} />
            : mode === 'correct' && data.status === 'validee' ? <CorrectPanel entry={data} onDone={() => setMode(null)} />
              : <Sheet entry={data} typed={!!typed} />}
        </>
      )}
    </LedgerFrame>
  )
}

function Sheet({ entry, typed }: { entry: Entry; typed: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [moving, setMoving] = useState<string | null>(null)
  const [moved, setMoved] = useState(false)
  const decimals = decimalsOf(entry.total)
  const movable = !isDraft(entry) && canHere('analytic_entry.manage')
  const line = entry.lines.find((l) => l.id === moving)
  const facts: [string, string | null | false][] = [
    ['journal', entry.journal],
    ['date', showDates(entry.entry_date) + (entry.inventory ? ` (${t('accounting.period.inventory')})` : '')],
    ['document', [entry.document_number, showDates(entry.document_date)].filter(Boolean).join(' · ')],
    ['origin', entry.origin !== 'manuelle' && t(`accounting.entry.origins.${entry.origin}`)],
    ['author', entry.origin !== 'automatique' && (entry.edited_by && entry.edited_by !== entry.created_by ? t('accounting.entry.editedBy', { author: entry.created_by, editor: entry.edited_by }) : entry.created_by)],
    ['validated', entry.validated_at && showDates(t('accounting.entry.validatedBy', { name: entry.validated_by, date: entry.validated_at.slice(0, 10) }))],
    ['reversal', entry.reverses_on && showDates(entry.reverses_on)],
    ['reason', entry.reason],
  ]
  return (
    <>
      <section className="space-y-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong className="text-lg">{entry.label}</strong>
          <Badge tone={ENTRY_TONES[entry.status]}>{t(`accounting.entry.statuses.${entry.status}`)}</Badge>
          {entry.is_late && <Badge tone="warning">{t('accounting.entry.late')}</Badge>}
        </p>
        {entry.is_late && <p className="text-sm">{t('accounting.entry.lateHelp')}</p>}
        {isDraft(entry) && entry.reason_back && <p role="status" className="rounded bg-amber-50 p-3 text-sm text-amber-900">{t('accounting.entry.sentBack', { reason: entry.reason_back })}</p>}
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {facts.filter(([, value]) => value).map(([name, value]) => (
            <div key={name}><dt className="text-neutral-600">{t(`accounting.entry.facts.${name}`)}</dt><dd>{value}</dd></div>
          ))}
        </dl>
        {entry.origin === 'automatique' && canHere('posting_rule.view') && <p className="text-sm"><Link className="underline" to={`/pieces-comptables?entry=${entry.id}`}>{t('accounting.entry.documents')}</Link></p>}
        {entry.linked.length > 0 && (
          <p className="text-sm">{t('accounting.entry.linked')} {entry.linked.map((l, i) => (
            <span key={l.id}>{i > 0 && ', '}<Link className="underline" to={`/ecritures/${l.id}`}>{l.reference}</Link> ({t(`accounting.entry.origins.${l.origin}`)})</span>
          ))}</p>
        )}
      </section>
      <section>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th className="py-2 pr-3">{t('accounting.entry.account')}</th>
                <th className="py-2 pr-3">{t('accounting.entry.details')}</th>
                <th className="py-2 pr-3 text-right">{t('accounting.debit')}</th>
                <th className="py-2 text-right">{t('accounting.credit')}</th>
              </tr>
            </thead>
            <tbody>
              {entry.lines.map((l, i) => (
                <tr key={i} className="border-t align-top">
                  <td className="py-2 pr-3"><strong className="tabular-nums">{l.account_number}</strong> {l.account_label}</td>
                  <td className="py-2 pr-3 text-neutral-600">
                    {[l.third_party, l.label !== entry.label && l.label, l.department, l.establishment, l.due_on && t('accounting.entry.dueOn', { date: showDates(l.due_on) })].filter(Boolean).join(' · ')}
                    {l.currency && <span className="block">{showDates(t('accounting.entry.converted', { amount: amount(l.original_amount, l.currency), rate: Number(l.rate).toLocaleString('fr-FR', { maximumFractionDigits: 10 }), date: l.rate_date ?? '' }))}</span>}
                    {movable && l.department_id && <button type="button" className="block underline" aria-label={t('accounting.analytic.reclassNamed', { account: l.account_number })} onClick={() => { setMoved(false); setMoving(l.id) }}>{t('accounting.analytic.reclass')}</button>}
                  </td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums">{figure(l.debit, decimals)}</td>
                  <td className="whitespace-nowrap py-2 text-right tabular-nums">{figure(l.credit, decimals)}</td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t font-semibold">
                <td className="py-2" colSpan={2}>{t('accounting.total', { currency: entry.currency })}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{figure(entry.total, decimals)}</td>
                <td className="py-2 text-right tabular-nums">{figure(entry.total, decimals)}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </section>
      {line && (
        <section className="space-y-3">
          <CardTitle action={<Button onClick={() => setMoving(null)}>{t('accounting.entry.leave')}</Button>}>{t('accounting.analytic.reclassTitle')}</CardTitle>
          <ReclassForm key={line.id} line={line} onDone={() => { setMoving(null); setMoved(true) }} />
        </section>
      )}
      {moved && <p role="status" className="text-sm">{t('accounting.analytic.reclassed')} <Link className="underline" to="/analytique">{t('menu.accounting.analytics')}</Link></p>}
      <Files entry={entry} />
      {isDraft(entry) && <Decide entry={entry} typed={typed} />}
      {entry.hash && <p className="break-all text-xs text-neutral-600">{t('accounting.entry.hash', { hash: entry.hash })}</p>}
    </>
  )
}

/** Valider soi-même, demander à une autre personne, renvoyer ou supprimer. */
function Decide({ entry, typed }: { entry: Entry; typed: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [back, setBack] = useState(false)
  const act = useOrgMutation<Entry, { action: string; reason?: string }>(({ action, ...body }) => ({ path: `accounting/entries/${entry.id}/${action}`, here: true, body: { version: entry.version, ...body } }), () => setBack(false))
  const remove = useOrgMutation(() => ({ path: `accounting/entries/${entry.id}`, method: 'DELETE', here: true, body: { version: entry.version } }), () => navigate('/ecritures', { replace: true }))
  const waiting = entry.status === 'a_approuver'
  const mayValidate = canHere('journal_entry.validate')
  const busy = act.isPending || remove.isPending
  const direct = mayValidate && !entry.needs_other
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.entry.next')}</CardTitle>
      {entry.proof_missing && <p>{t('accounting.entry.proofMissing')}</p>}
      {entry.needs_other && <p>{t(waiting ? 'accounting.entry.waiting' : 'accounting.entry.needsOther')}</p>}
      {!entry.needs_other && !mayValidate && <p>{t(waiting ? 'accounting.entry.waiting' : 'accounting.entry.toSubmit')}</p>}
      <div className="flex flex-wrap gap-2">
        {direct && <Button variant="primary" disabled={busy || entry.proof_missing} onClick={() => { if (window.confirm(t('accounting.entry.validateConfirm'))) act.mutate({ action: 'validate' }) }}>{t('accounting.entry.validate')}</Button>}
        {typed && !direct && !waiting && canHere('journal_entry.edit') && <Button variant="primary" disabled={busy || entry.proof_missing} onClick={() => act.mutate({ action: 'submit' })}>{t('accounting.entry.submit')}</Button>}
        {waiting && direct && !back && <Button disabled={busy} onClick={() => setBack(true)}>{t('accounting.entry.sendBack')}</Button>}
        {typed && canHere('journal_entry.edit') && <Button disabled={busy} onClick={() => { if (window.confirm(t('accounting.entry.deleteConfirm'))) remove.mutate(undefined) }}>{t('accounting.entry.delete')}</Button>}
      </div>
      {back
        ? (
          <Form pending={act.isPending} error={act.error} submit={t('accounting.entry.sendBack')} onSubmit={(v) => act.mutate({ action: 'send-back', reason: v.reason })}>
            <Field name="reason" label={t('accounting.entry.sendBackReason')} maxLength={300} required />
          </Form>
        )
        : <ErrorMessage error={act.error ?? remove.error} />}
    </section>
  )
}

function Files({ entry }: { entry: Entry }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const context = { organisationId, establishmentId }
  const queryClient = useQueryClient()
  const [error, setError] = useState<unknown>(null)
  const [added, setAdded] = useState(0)
  const editable = isDraft(entry) && canHere('journal_entry.edit')
  const add = useMutation({
    mutationFn: (form: FormData) => upload<Entry>(`accounting/entries/${entry.id}/files`, context, form),
    onSuccess: async () => { setAdded(added + 1); await queryClient.invalidateQueries({ queryKey: ['org', organisationId] }) },
  })
  const remove = useOrgMutation<Entry, string>((id) => ({ path: `accounting/entry-files/${id}`, method: 'DELETE', here: true }))
  if (!editable && entry.files.length === 0) return null
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.entry.files')}</CardTitle>
      {entry.files.length > 0 && (
        <ul className="divide-y">
          {entry.files.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <span>{f.name}</span>
              <span className="flex gap-2">
                <Button aria-label={t('accounting.entry.downloadNamed', { name: f.name })} onClick={() => { setError(null); download(`accounting/entry-files/${f.id}`, context).catch(setError) }}>{t('accounting.entry.download')}</Button>
                {editable && <Button aria-label={t('accounting.entry.removeNamed', { name: f.name })} disabled={remove.isPending} onClick={() => remove.mutate(f.id)}>{t('accounting.entry.remove')}</Button>}
              </span>
            </li>
          ))}
        </ul>
      )}
      <ErrorMessage error={error ?? remove.error} />
      {editable && (
        <>
          <form key={added} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
            <Field name="name" label={t('accounting.entry.fileName')} defaultValue={entry.document_number} maxLength={100} required />
            <Field name="file" type="file" accept="image/jpeg,image/png,application/pdf" label={t('accounting.entry.file')} required />
            <Button type="submit" variant="secondary" disabled={add.isPending}>{t('accounting.entry.addFile')}</Button>
          </form>
          <ErrorMessage error={add.error} />
        </>
      )}
    </section>
  )
}

function EditPanel({ entry, onDone }: { entry: Entry; onDone: () => void }) {
  const { t } = useTranslation()
  const editor = useEditorData()
  const save = useOrgMutation<Entry, Record<string, unknown>>((body) => ({ path: `accounting/entries/${entry.id}`, method: 'PUT', here: true, body: { ...body, version: entry.version } }), onDone)
  return (
    <div className="space-y-4">
      <Button onClick={onDone}>{t('accounting.entry.leave')}</Button>
      <ErrorMessage error={editor.error} />
      {editor.data && <EntryEditor {...editor.data} initial={fromEntry(entry)} pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate} />}
    </div>
  )
}

/** Correction : l'originale en négatif, puis l'exacte si on la saisit (6.5). */
function CorrectPanel({ entry, onDone }: { entry: Entry; onDone: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const editor = useEditorData()
  const [reason, setReason] = useState('')
  const [only, setOnly] = useState(false)
  const save = useOrgMutation<Entry, Record<string, unknown> | null>((exact) => ({ path: `accounting/entries/${entry.id}/correct`, here: true, body: { version: entry.version, reason, exact } }), (made) => {
    onDone()
    navigate(`/ecritures/${made.id}`)
  })
  const why = <Field label={t('accounting.entry.correctReason')} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} required />
  return (
    <div className="space-y-4">
      <Button onClick={onDone}>{t('accounting.entry.leave')}</Button>
      <section className="space-y-3">
        <CardTitle>{t('accounting.entry.correctTitle', { reference: entry.reference })}</CardTitle>
        <p className="text-sm">{t('accounting.entry.correctHelp')}</p>
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> {t('accounting.entry.cancelOnly')}</label>
        {only && (
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(null) }}>
            {why}
            <ErrorMessage error={save.error} />
            <Button type="submit" disabled={save.isPending}>{t('accounting.entry.cancelEntry')}</Button>
          </form>
        )}
      </section>
      <ErrorMessage error={editor.error} />
      {!only && editor.data && (
        <EntryEditor {...editor.data} correcting initial={fromEntry(entry)} pending={save.isPending} error={save.error} submit={t('accounting.entry.correctSubmit')}
          onSubmit={save.mutate}>
          <section>{why}</section>
        </EntryEditor>
      )}
    </div>
  )
}

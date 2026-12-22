import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect } from '@/features/admin/shared'
import { amount, openPdf } from './billing'

type Schemas = components['schemas']
type Customer = Schemas['OverdueCustomer']
type Reminder = Schemas['Reminder']
type Messages = Schemas['ReminderMessages']['messages']
type Money = { currency: string; amount: string }

const sums = (rows: readonly Money[]) => rows.map((r) => amount(r.amount, r.currency)).join(' + ')
const day = (value: string) => new Date(`${value}T00:00:00`).toLocaleDateString('fr-FR')

/** Relances des factures échues : le logiciel prépare, une personne envoie. */
export function RemindersPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const overdue = useHereQuery<Schemas['ReminderMessages']>('socle/reminders/overdue')
  const title = t('menu.socle.reminders')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const rows = overdue.data?.customers ?? []
  const ready = rows.filter((r) => r.ready)
  const others = rows.filter((r) => !r.ready)
  const cards = (list: Customer[]) => list.map((row) => (
    <CustomerCard key={row.customer_id} row={row} messages={overdue.data?.messages ?? {}} />
  ))
  return (
    <AdminPage title={title}>
      <p className="text-sm">{t('reminders.intro')}</p>
      <ErrorMessage error={overdue.error} />
      {overdue.data && rows.length === 0 && <p>{t('reminders.none')}</p>}
      {ready.length > 0 && <section className="space-y-3"><h2 className="text-lg font-medium">{t('reminders.ready', { count: ready.length })}</h2>{cards(ready)}</section>}
      {others.length > 0 && <section className="space-y-3"><h2 className="text-lg font-medium">{t('reminders.others')}</h2>{cards(others)}</section>}
      <History />
    </AdminPage>
  )
}

function CustomerCard({ row, messages }: { row: Customer; messages: Messages }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const pause = useOrgMutation<void, { id: string; reason?: string }>(({ id, reason }) => ({
    path: `socle/invoices/${id}/reminder-pause`, here: true, method: reason ? 'POST' : 'DELETE', body: reason ? { reason } : undefined,
  }))
  const askPause = (id: string) => {
    const reason = window.prompt(t('reminders.pauseReason'))?.trim()
    if (reason) pause.mutate({ id, reason })
  }
  return (
    <article className="space-y-2 rounded border border-neutral-300 p-3" aria-label={row.customer_name}>
      <p>
        <Link className="font-medium underline" to={`/clients/${row.customer_id}`}>{row.customer_name}</Link>
        {' '}· <strong>{sums(row.totals)}</strong> · {t('reminders.late', { count: row.late })}
      </p>
      {row.credits.length > 0 && <p className="text-sm text-amber-700">{t('reminders.credit', { value: sums(row.credits) })}</p>}
      {row.exhausted && <p className="text-sm text-red-700">{t('reminders.exhausted')}</p>}
      <ul className="text-sm">
        {row.invoices.map((i) => (
          <li key={i.invoice_id}>
            <Link className="underline" to={`/factures/${i.invoice_id}`}>{i.number}</Link>
            {' '}· {amount(i.balance, i.currency)} · {t('invoices.dueOn', { date: day(i.due_date) })}
            {i.last && ` · ${t('reminders.past', { count: i.reminders, date: day(i.last) })}`}
            {i.pause && ` · ${t('reminders.paused', { reason: i.pause })}`}
            {' '}·{' '}
            <button type="button" className="underline" disabled={pause.isPending}
              onClick={() => (i.pause ? pause.mutate({ id: i.invoice_id }) : askPause(i.invoice_id))}>
              {t(i.pause ? 'reminders.resume' : 'reminders.pause')}
            </button>
          </li>
        ))}
      </ul>
      <ErrorMessage error={pause.error} />
      {row.invoices.some((i) => !i.pause) && !open && <Button variant="primary" onClick={() => setOpen(true)}>{t('reminders.prepare')}</Button>}
      {open && <Letter row={row} messages={messages} close={() => setOpen(false)} />}
    </article>
  )
}

function Letter({ row, messages, close }: { row: Customer; messages: Messages; close: () => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const suggested = (code: string) => messages[code]?.[row.level] ?? ''
  const [language, setLanguage] = useState(row.language)
  const [text, setText] = useState(suggested(row.language))
  const [email, setEmail] = useState(row.email)
  const [note, setNote] = useState('')
  const [pdfError, setPdfError] = useState<unknown>(null)
  const body = { customer_id: row.customer_id, message: text, language }
  const again = row.reminded_today
  const create = useOrgMutation<Reminder, boolean>((handed) => ({
    path: 'socle/reminders', here: true, body: { ...body, email: handed ? '' : email, handed, note, again },
  }), close)
  return (
    <form className="space-y-3 border-t border-neutral-300 pt-3" onSubmit={(e) => { e.preventDefault(); create.mutate(false) }}>
      <p className="text-sm font-medium">{t(`reminders.levels.${row.level}`)}</p>
      {again && <p className="text-sm text-amber-700">{t('reminders.again')}</p>}
      <LanguageSelect label={t('reminders.language')} value={language} onChange={(e) => {
        // Un message retouché n'est jamais remplacé.
        if (text === suggested(language)) setText(suggested(e.target.value))
        setLanguage(e.target.value)
      }} />
      <label className="block space-y-1 text-sm font-medium">
        {t('reminders.message')}
        <textarea className="w-full rounded border border-neutral-300 bg-white p-2 font-normal" rows={4} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <Field type="email" required label={t('reminders.email')} value={email} onChange={(e) => setEmail(e.target.value)} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={create.isPending}>{t('reminders.send')}</Button>
        <Button onClick={() => {
          setPdfError(null)
          openPdf('socle/reminders/preview', { organisationId, establishmentId }, body).catch(setPdfError)
        }}>{t('reminders.preview')}</Button>
        <Button onClick={close}>{t('reminders.cancel')}</Button>
      </div>
      <details className="text-sm">
        <summary>{t('reminders.handed')}</summary>
        <div className="space-y-2 pt-2">
          <Field label={t('reminders.note')} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
          <Button disabled={create.isPending} onClick={() => create.mutate(true)}>{t('reminders.record')}</Button>
        </div>
      </details>
      <ErrorMessage error={create.error ?? pdfError} />
    </form>
  )
}

function History() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const list = useHereQuery<Reminder[]>('socle/reminders')
  const [pdfError, setPdfError] = useState<unknown>(null)
  const retry = useOrgMutation<Reminder, string>((id) => ({ path: `socle/reminders/${id}/retry`, here: true }))
  if (!list.data?.length) return null
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('reminders.history')}</h2>
      <ul className="text-sm">
        {list.data.map((r) => (
          <li key={r.id}>
            <button type="button" className="underline" onClick={() => {
              setPdfError(null)
              openPdf(`socle/reminders/${r.id}/pdf`, { organisationId, establishmentId }).catch(setPdfError)
            }}>{day(r.day)}</button>
            {' '}· {r.customer_name} · {t(`reminders.levels.${r.level}`)} · {r.totals.join(' + ')} · {t(`reminders.statuses.${r.status}`)}
            {r.email && ` · ${r.email}`}{r.note && ` · ${r.note}`}
            {r.status === 'echec' && <> · <button type="button" className="underline" onClick={() => retry.mutate(r.id)}>{t('confirmation.retry')}</button></>}
          </li>
        ))}
      </ul>
      <ErrorMessage error={retry.error ?? pdfError} />
    </section>
  )
}

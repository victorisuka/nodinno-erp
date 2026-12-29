import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { CustomerChooser, type Chosen } from '@/features/pms/ReservationsPages'
import { upload } from '@/features/socle/billing'
import type { Review, ReviewLine } from './surveys'

/** Un avis lu sur une plateforme. Le client ne se rattache que si c'est certain. */
export function NewReview({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const [form, setForm] = useState({ platform: '', published_on: '', rating: '', scale: '5', author: '', body: '', url: '' })
  const [customer, setCustomer] = useState<Chosen>(null)
  const save = useOrgMutation<Review, void>(() => ({ path: 'crm/reviews', here: true, body: { ...form, scale: Number(form.scale), rating: form.rating.replace(',', '.'), customer_id: customer?.id ?? null } }), onDone)
  const field = (name: keyof typeof form) => ({ label: t(`reviews.fields.${name}`), value: form[name], autoComplete: 'off', onChange: (e: { target: { value: string } }) => setForm({ ...form, [name]: e.target.value }) })
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field {...field('platform')} required maxLength={40} />
        <Field {...field('published_on')} type="date" required />
        <Field {...field('rating')} inputMode="decimal" required maxLength={4} />
        <Select label={t('reviews.fields.scale')} value={form.scale} onChange={(e) => setForm({ ...form, scale: e.target.value })}>
          {['5', '10'].map((n) => <option key={n} value={n}>{n}</option>)}
        </Select>
        <Field {...field('author')} maxLength={100} />
        <Field {...field('url')} type="url" placeholder="https://" maxLength={500} />
      </div>
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium text-neutral-700">{t('reviews.fields.body')}</span>
        <textarea className="control min-h-24" maxLength={4000} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} />
      </label>
      <CustomerChooser label={t('reviews.customer')} chosen={customer} onChoose={setCustomer} />
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('reviews.save')}</Button>
    </form>
  )
}

/** La réponse se publie sur la plateforme ; ici, on en garde la trace. */
export function ReviewAnswer({ row }: { row: Review }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [body, setBody] = useState(row.answer)
  const [answered_on, setOn] = useState(row.answered_on ?? '')
  const save = useOrgMutation<Review, void>(() => ({ path: `crm/reviews/${row.id}/answer`, here: true, body: { body, answered_on } }), () => setOpen(false))
  if (!open) return <Button onClick={() => setOpen(true)}>{t(row.answer ? 'reviews.changeAnswer' : 'reviews.noteAnswer')}</Button>
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <p className="text-sm text-neutral-600">{t('reviews.answerHelp')}</p>
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium text-neutral-700">{t('reviews.answer')}</span>
        <textarea className="control min-h-24" required maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} />
      </label>
      <Field label={t('reviews.answeredOn')} type="date" required value={answered_on} onChange={(e) => setOn(e.target.value)} />
      <ErrorMessage error={save.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending}>{t('reviews.save')}</Button>
        <Button onClick={() => setOpen(false)}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

/** Fichier CSV : d'abord un contrôle, puis l'enregistrement. */
export function ReviewImport() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const client = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const run = useMutation({
    mutationFn: (confirm: boolean) => {
      const form = new FormData()
      form.set('file', file as File)
      form.set('confirm', String(confirm))
      return upload<ReviewLine[]>('crm/reviews/import', { organisationId, establishmentId }, form)
    },
    onSuccess: (_lines, confirm) => (confirm ? client.invalidateQueries({ queryKey: ['org', organisationId] }) : undefined),
  })
  const count = (status: ReviewLine['status']) => run.data?.filter((l) => l.status === status).length ?? 0
  const refused = run.data?.filter((l) => l.status === 'refuse') ?? []
  const done = run.isSuccess && run.variables
  return (
    <div className="space-y-4">
      <p className="text-sm text-neutral-600">{t('reviews.importHelp')}</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); run.mutate(false) }}>
        <Field label={t('crm.importFile')} type="file" accept=".csv,text/csv" required onChange={(e) => { setFile(e.target.files?.[0] ?? null); run.reset() }} />
        <Button type="submit" disabled={!file || run.isPending}>{t('crm.importCheck')}</Button>
      </form>
      <ErrorMessage error={run.error} />
      {run.data && <p role="status">{t(done ? 'reviews.importDone' : 'reviews.importReady', { ready: count('a_ajouter'), known: count('deja_connu'), refused: refused.length })}</p>}
      {refused.length > 0 && <ul className="text-sm">{refused.map((l) => <li key={l.line}>{t('reviews.importLine', { line: l.line, message: l.message })}</li>)}</ul>}
      {run.data && !done && count('a_ajouter') > 0 && <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate(true)}>{t('reviews.importConfirm', { count: count('a_ajouter') })}</Button>}
    </div>
  )
}

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { bodyOf, linesOf, localTime, moment, pieces, totalOf, useTicketOptions, type LaundryArticle, type LaundryCustomer, type LaundryStay, type LaundryTicket, type LaundryTicketPreview, type Service, type TicketLine } from './model'

type Owner = { stay_id: string | null; customer_id: string | null; label: string; note?: string }

/** Les articles d'un ticket : on choisit dans le tarif, on compte, on note l'état. */
export function LinesEditor({ lines, currency, onChange, preview }: { lines: TicketLine[]; currency: string; onChange: (lines: TicketLine[]) => void; preview?: LaundryTicketPreview }) {
  const { t } = useTranslation()
  const articles = useHereQuery<LaundryArticle[]>('laundry/articles')
  const change = (index: number, part: Partial<TicketLine>) => onChange(lines.map((l, i) => (i === index ? { ...l, ...part } : l)))
  const add = (value: string) => {
    const [id, service] = value.split(' ')
    const article = articles.data?.find((a) => a.id === id)
    if (article) onChange([...lines, { article_id: id, service: service as Service, name: article.name, quantity: '1', colour: '', brand: '', condition: '', ...(lines[0]?.unit_price !== undefined && { unit_price: '' }) }])
  }
  return (
    <fieldset className="space-y-3">
      <legend className="font-semibold">{t('laundry.tickets.articles')}</legend>
      <ErrorMessage error={articles.error} />
      {articles.data?.length === 0 && <p>{t('laundry.tickets.noArticle')}</p>}
      {lines.map((line, i) => (
        <div key={i} role="group" aria-label={t('laundry.tickets.lineNumber', { number: i + 1 })} className="space-y-2 border-t pt-3">
          <p className="flex flex-wrap justify-between gap-2"><strong>{line.name}, {t(`laundry.tickets.services.${line.service}`)}</strong>{preview?.lines[i] && <span className="tabular-nums">{amount(preview.lines[i].total, currency)}</span>}</p>
          <div className="grid grid-cols-2 items-end gap-3 sm:grid-cols-4">
            <Field label={t('laundry.quantity')} required inputMode="numeric" pattern="[1-9][0-9]*" value={line.quantity} onChange={(e) => change(i, { quantity: e.target.value })} />
            <Field label={t('laundry.colour')} maxLength={30} value={line.colour} onChange={(e) => change(i, { colour: e.target.value })} />
            <Field label={t('laundry.tickets.brand')} maxLength={40} value={line.brand} onChange={(e) => change(i, { brand: e.target.value })} />
            <Field label={t('laundry.tickets.condition')} maxLength={200} value={line.condition} onChange={(e) => change(i, { condition: e.target.value })} />
            {line.unit_price !== undefined && <Field label={t('laundry.tickets.unitPrice')} inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" placeholder={t('laundry.tickets.listPrice')} value={line.unit_price} onChange={(e) => change(i, { unit_price: e.target.value })} />}
          </div>
          <Button aria-label={t('laundry.tickets.removeNamed', { name: line.name })} onClick={() => onChange(lines.filter((_, n) => n !== i))}>{t('laundry.remove')}</Button>
        </div>
      ))}
      {!!articles.data?.length && (
        <Select label={t('laundry.tickets.addArticle')} value="" onChange={(e) => add(e.target.value)}>
          <option value="">{t('laundry.choose')}</option>
          {articles.data.flatMap((a) => a.prices.map((p) => <option key={`${a.id} ${p.service}`} value={`${a.id} ${p.service}`}>{t('laundry.tickets.option', { name: a.name, service: t(`laundry.tickets.services.${p.service}`), price: amount(p.price, currency) })}</option>))}
        </Select>
      )}
    </fieldset>
  )
}

/** À qui est le linge : une chambre occupée, ou un client extérieur. */
function OwnerPicker({ stays, onPick }: { stays: boolean; onPick: (owner: Owner) => void }) {
  const { t } = useTranslation()
  const [room, setRoom] = useState(stays)
  const [search, setSearch] = useState('')
  const query = search.trim()
  const guests = useHereQuery<LaundryStay[]>(`laundry/tickets/stays?q=${encodeURIComponent(query)}`, room && !!query)
  const customers = useHereQuery<LaundryCustomer[]>(`laundry/tickets/customers?q=${encodeURIComponent(query)}`, !room && query.length > 1)
  const found: Owner[] | undefined = room
    ? guests.data?.map((s) => ({ stay_id: s.stay_id, customer_id: null, label: t('laundry.tickets.roomGuest', { room: s.room, name: s.names }), note: [t('laundry.tickets.until', { date: showDates(s.departure) }), s.refusal && t(`laundry.tickets.refusals.${s.refusal}`)].filter(Boolean).join(' · ') }))
    : customers.data?.map((c) => ({ stay_id: null, customer_id: c.id, label: c.name, note: c.number }))
  const switchTo = (value: boolean) => { setRoom(value); setSearch('') }
  return (
    <fieldset className="space-y-3">
      <legend className="font-semibold">{t('laundry.tickets.owner')}</legend>
      {stays && (
        <div className="flex flex-wrap gap-4">
          <label className="flex min-h-11 items-center gap-2"><input type="radio" name="owner" checked={room} onChange={() => switchTo(true)} /> {t('laundry.tickets.inRoom')}</label>
          <label className="flex min-h-11 items-center gap-2"><input type="radio" name="owner" checked={!room} onChange={() => switchTo(false)} /> {t('laundry.tickets.outside')}</label>
        </div>
      )}
      <Field label={t(room ? 'laundry.tickets.findRoom' : 'laundry.tickets.findCustomer')} autoComplete="off" value={search} onChange={(e) => setSearch(e.target.value)} />
      <ErrorMessage error={guests.error ?? customers.error} />
      {query && found?.length === 0 && <p>{t(room ? 'laundry.tickets.noRoom' : 'laundry.tickets.noCustomer')}</p>}
      {query && (
        <ul className="space-y-2">
          {found?.map((o) => (
            <li key={o.stay_id ?? o.customer_id}>
              <button type="button" className="min-h-11 w-full rounded border border-neutral-300 bg-white px-3 py-2 text-left hover:bg-neutral-50" onClick={() => onPick(o)}>
                <strong>{o.label}</strong><span className="block text-sm text-neutral-600">{o.note}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </fieldset>
  )
}

/** Recevoir du linge, ou corriger un dépôt qui n'est pas confirmé (E194). */
export function TicketForm({ row, onDone, onCancel }: { row?: LaundryTicket; onDone: (ticket: LaundryTicket) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const options = useTicketOptions()
  // Le même dépôt, renvoyé après une coupure, ne compte qu'une fois.
  const [gesture] = useState(() => crypto.randomUUID())
  const [owner, setOwner] = useState<Owner | null>(row ? { stay_id: row.stay_id, customer_id: row.stay_id ? null : row.customer_id, label: [row.room && t('laundry.tickets.room', { room: row.room }), row.guest].filter(Boolean).join(' · ') || row.number } : null)
  const [values, setValues] = useState({ express: row?.express ?? false, promised: row ? localTime(row.promised_at) : '', instructions: row?.instructions ?? '', announced: row?.announced == null ? '' : String(row.announced) })
  const [lines, setLines] = useState<TicketLine[]>(row ? linesOf(row) : [])
  const set = (part: Partial<typeof values>) => setValues({ ...values, ...part })
  const total = totalOf(lines)
  const ready = !!owner && lines.length > 0 && lines.every((l) => pieces(l.quantity))
  const body = { stay_id: owner?.stay_id ?? null, customer_id: owner?.customer_id ?? null, express: values.express, promised_at: values.promised ? new Date(values.promised).toISOString() : null, lines: bodyOf(lines) }
  const preview = useQuery({
    queryKey: ['laundry-preview', organisationId, establishmentId, JSON.stringify(body)],
    queryFn: () => request<LaundryTicketPreview>('laundry/tickets/preview', { method: 'POST', organisationId, establishmentId, body }),
    enabled: ready, retry: false,
  })
  const save = useOrgMutation<LaundryTicket>(() => ({
    path: `laundry/tickets${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { ...body, ...(row ? { version: row.version } : { gesture_id: gesture }), instructions: values.instructions, announced: pieces(values.announced) },
  }), onDone)
  const title = t(row ? 'laundry.tickets.edit' : 'laundry.tickets.new')
  const seen = ready ? preview.data : undefined
  return (
    <form aria-label={title} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{title}</CardTitle>
      <ErrorMessage error={options.error} />
      {owner ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-neutral-100 px-3 py-2"><span><strong>{owner.label}</strong><span className="block text-sm text-neutral-600">{owner.note}</span></span><Button onClick={() => setOwner(null)}>{t('laundry.tickets.change')}</Button></div>
      ) : options.data && <OwnerPicker stays={options.data.stays} onPick={setOwner} />}
      {options.data && <LinesEditor lines={lines} currency={options.data.currency} onChange={setLines} preview={seen} />}
      {options.data && <label className="flex gap-2"><input type="checkbox" checked={values.express} onChange={(e) => set({ express: e.target.checked })} /> {t('laundry.tickets.expressChoice', { percent: options.data.express_percent })}</label>}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <Field type="datetime-local" label={t('laundry.tickets.promised')} required={!!seen && !seen.promised_at} value={values.promised} onChange={(e) => set({ promised: e.target.value })} />
          <p className="text-sm text-neutral-600">{!values.promised && seen?.promised_at ? t('laundry.tickets.promisedAuto', { date: moment(seen.promised_at) }) : t(seen && !seen.promised_at ? 'laundry.tickets.promisedNeeded' : 'laundry.tickets.promisedHelp', { cutoff: options.data?.cutoff ?? '—' })}</p>
        </div>
        <Field label={t('laundry.tickets.announced')} inputMode="numeric" pattern="[0-9]*" value={values.announced} onChange={(e) => set({ announced: e.target.value })} />
      </div>
      <Field label={t('laundry.tickets.instructions')} maxLength={300} value={values.instructions} onChange={(e) => set({ instructions: e.target.value })} />
      {seen?.after_departure && <p className="text-sm font-semibold text-amber-800">{t('laundry.tickets.afterDeparture')}</p>}
      {seen && <p className="text-lg"><strong>{t('laundry.tickets.totalOf', { count: total, total: amount(seen.total, seen.currency) })}</strong></p>}
      <ErrorMessage error={(ready ? preview.error : null) ?? save.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!ready || save.isPending}>{t(row ? 'profile.save' : 'laundry.tickets.save')}</Button>
    </form>
  )
}

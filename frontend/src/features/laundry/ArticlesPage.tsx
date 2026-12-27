import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { SERVICES, decimal, pieces, useTicketOptions, type LaundryArticle, type LaundryTicketOptions } from './model'
import { LinenPage } from './shared'

/** Tarif du linge des clients : un prix et un délai par service (E194). */
export function LaundryArticlesPage() {
  const { t } = useTranslation()
  const options = useTicketOptions()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState('')
  const list = useHereQuery<LaundryArticle[]>(`laundry/articles${archived ? '?archived=true' : ''}`)
  const archive = useOrgMutation<LaundryArticle, LaundryArticle>((row) => ({ path: `laundry/articles/${row.id}/archive`, here: true, body: { version: row.version, archived: row.status === 'actif' } }))
  const data = options.data
  return (
    <LinenPage title={t('menu.laundry.articles')} subtitle={t('laundry.articles.help')} loading={options.isPending || list.isPending} error={options.error ?? list.error}
      actions={editing !== 'new' && <Button variant="primary" onClick={() => setEditing('new')}>{t('laundry.articles.new')}</Button>}>
      {data && editing === 'new' && <ArticleForm options={data} onDone={() => setEditing('')} />}
      {data && <p className="text-sm text-neutral-600">{t(data.prices_include_tax ? 'laundry.articles.taxIncluded' : 'laundry.articles.taxExcluded')}</p>}
      <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('laundry.articles.showArchived')}</label>
      <ErrorMessage error={archive.error} />
      {list.data?.length === 0 && editing !== 'new' && <p>{t('laundry.articles.none')}</p>}
      <ul className="divide-y">
        {data && list.data?.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p><strong>{row.name}</strong> {row.status === 'archive' && <Badge>{t('laundry.archived')}</Badge>}</p>
                {row.prices.map((p) => <p key={p.service} className="text-sm text-neutral-600 first-letter:uppercase">{t('laundry.articles.price', { service: t(`laundry.tickets.services.${p.service}`), price: amount(p.price, data.currency), count: p.delay_hours })}</p>)}
              </div>
              <span className="flex gap-2">
                {row.status === 'actif' && editing !== row.id && <Button aria-label={t('laundry.editNamed', { name: row.name })} onClick={() => setEditing(row.id)}>{t('laundry.edit')}</Button>}
                <Button aria-label={t(row.status === 'actif' ? 'laundry.archiveNamed' : 'laundry.reactivateNamed', { name: row.name })} disabled={archive.isPending} onClick={() => archive.mutate(row)}>{t(row.status === 'actif' ? 'laundry.archive' : 'laundry.reactivate')}</Button>
              </span>
            </div>
            {editing === row.id && <ArticleForm row={row} options={data} onDone={() => setEditing('')} />}
          </li>
        ))}
      </ul>
    </LinenPage>
  )
}

function ArticleForm({ row, options, onDone }: { row?: LaundryArticle; options: LaundryTicketOptions; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(row?.name ?? '')
  const [family, setFamily] = useState(row?.sales_family ?? '')
  const [prices, setPrices] = useState(SERVICES.map((service) => { const p = row?.prices.find((x) => x.service === service); return { service, price: p?.price ?? '', delay: p ? String(p.delay_hours) : '' } }))
  const change = (index: number, part: Partial<(typeof prices)[number]>) => setPrices(prices.map((p, i) => (i === index ? { ...p, ...part } : p)))
  const offered = prices.filter((p) => p.price.trim() || p.delay.trim())
  const save = useOrgMutation<LaundryArticle>(() => ({
    path: `laundry/articles${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { ...(row && { version: row.version }), name, sales_family: family, prices: offered.map((p) => ({ service: p.service, price: decimal(p.price), delay_hours: pieces(p.delay) })) },
  }), onDone)
  return (
    <form aria-label={row?.name ?? t('laundry.articles.new')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('laundry.name')} required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
        <Select label={t('laundry.articles.family')} required value={family} onChange={(e) => setFamily(e.target.value)}>
          <option value="">{t('laundry.choose')}</option>
          {options.families.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
        </Select>
      </div>
      <p className="text-sm text-neutral-600">{t('laundry.articles.pricesHelp')}</p>
      {prices.map((p, i) => {
        const service = t(`laundry.tickets.services.${p.service}`)
        const used = !!(p.price.trim() || p.delay.trim())
        return (
          <div key={p.service} role="group" aria-label={service} className="grid grid-cols-2 items-end gap-3 sm:grid-cols-3">
            <p className="col-span-2 self-center font-semibold first-letter:uppercase sm:col-span-1">{service}</p>
            <Field label={t('laundry.articles.priceIn', { currency: options.currency })} required={used} inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" value={p.price} onChange={(e) => change(i, { price: e.target.value })} />
            <Field label={t('laundry.articles.delay')} required={used} inputMode="numeric" pattern="[1-9][0-9]*" value={p.delay} onChange={(e) => change(i, { delay: e.target.value })} />
          </div>
        )
      })}
      <ErrorMessage error={save.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={!offered.length || save.isPending}>{t(row ? 'profile.save' : 'laundry.articles.create')}</Button>
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

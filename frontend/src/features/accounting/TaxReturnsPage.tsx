import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { monthEnd } from './bank'
import { decimalsOf, figure, RETURN_TONES, TAX_BLOCKS, type TaxAmount, type TaxLinePage, type TaxReturn, type TaxReturnList } from './model'
import { LedgerFrame } from './shared'

/** E167 : déclarations préparatoires de taxe (Comptabilité, 10.1 et 10.4). */
export function TaxReturnsPage() {
  const { t } = useTranslation()
  return (
    <LedgerFrame title={t('menu.accounting.taxes')} help={t('accounting.taxes.help')}>
      {(situation) => (situation.ledger!.status === 'actif' ? <List /> : <p>{t('accounting.entry.inactive')}</p>)}
    </LedgerFrame>
  )
}

function List() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<TaxReturnList>('accounting/tax-returns')
  const data = found.data
  const open = data?.rows.some((r) => r.status === 'preparee')
  return (
    <>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && !open && canHere('tax_return.manage') && data.next_start && <Prepare start={data.next_start} first={data.first} />}
      {data?.rows.length === 0 && <p>{t('accounting.taxes.none')}</p>}
      {data && data.rows.length > 0 && (
        <ul className="divide-y">
          {data.rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <span className="flex flex-wrap items-center gap-2">
                <Link className="font-semibold underline" to={`/declarations-taxe/${r.id}`}>{showDates(t('accounting.taxes.period', { start: r.starts_on, end: r.ends_on }))}</Link>
                <Badge tone={RETURN_TONES[r.status]}>{t(`accounting.taxes.statuses.${r.status}`)}</Badge>
              </span>
              {r.due !== null && <span className="tabular-nums">{t(Number(r.due) < 0 ? 'accounting.taxes.creditOf' : 'accounting.taxes.dueOf', { amount: amount(Math.abs(Number(r.due)), data.currency) })}</span>}
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

function Prepare({ start, first }: { start: string; first: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const prepare = useOrgMutation<TaxReturn, Record<string, string>>((v) => ({
    path: 'accounting/tax-returns', here: true, body: { ends_on: monthEnd(v.last), ...(first ? { starts_on: `${v.first}-01` } : {}) },
  }), (made) => navigate(`/declarations-taxe/${made.id}`))
  const month = start.slice(0, 7)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.taxes.prepareTitle')}</CardTitle>
      <Form pending={prepare.isPending} error={prepare.error} submit={t('accounting.taxes.prepare')} onSubmit={prepare.mutate}>
        {first ? <Field type="month" name="first" label={t('accounting.taxes.firstMonth')} defaultValue={month} required /> : <p>{showDates(t('accounting.taxes.follows', { start }))}</p>}
        <Field type="month" name="last" label={t('accounting.taxes.lastMonth')} min={month} defaultValue={month} required />
      </Form>
    </section>
  )
}

export function TaxReturnPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<TaxReturn>(`accounting/tax-returns/${id}`)
  const data = found.data
  return (
    <LedgerFrame title={t('menu.accounting.taxes')} loading={found.isPending} error={found.error}>
      {() => data && <Detail data={data} />}
    </LedgerFrame>
  )
}

function Detail({ data }: { data: TaxReturn }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const remove = useOrgMutation(() => ({ path: `accounting/tax-returns/${data.id}`, method: 'DELETE', here: true }), () => navigate('/declarations-taxe'))
  const { figures, currency } = data
  const { checks } = figures
  const due = Number(figures.due)
  const can = data.status === 'preparee' && canHere('tax_return.manage')
  const rows = [['collected', figures.collected], ['deductible', figures.deductible], ['carried', figures.carried]] as const
  return (
    <>
      <p className="flex flex-wrap items-center gap-3 text-sm">
        <Link className="underline" to="/declarations-taxe">{t('accounting.taxes.back')}</Link>
        <strong>{showDates(t('accounting.taxes.period', { start: data.starts_on, end: data.ends_on }))}</strong>
        <Badge tone={RETURN_TONES[data.status]}>{t(`accounting.taxes.statuses.${data.status}`)}</Badge>
      </p>
      <section className="space-y-3">
        <dl className="max-w-xl divide-y">
          {rows.map(([name, value]) => <div key={name} className="flex justify-between gap-4 py-2"><dt>{t(`accounting.taxes.${name}`)}</dt><dd className="tabular-nums">{amount(value, currency)}</dd></div>)}
          <div className="flex justify-between gap-4 py-2 font-semibold"><dt>{t(due < 0 ? 'accounting.taxes.credit' : 'accounting.taxes.due')}</dt><dd className="tabular-nums">{amount(Math.abs(due), currency)}</dd></div>
        </dl>
        <p className="text-sm text-neutral-600">{t('accounting.taxes.notFiled')}</p>
        {data.status === 'arretee' && <p className="text-sm">{t('accounting.taxes.closedBy', { name: data.closed_by })} {data.entry_id && <Link className="underline" to={`/ecritures/${data.entry_id}`}>{data.entry_reference}</Link>}</p>}
        {data.note && <p className="text-sm">{t('accounting.taxes.noteShown', { note: data.note })}</p>}
      </section>
      {TAX_BLOCKS.map((block) => <Block key={block} data={data} block={block} rows={figures.blocks[block]} />)}
      <section className="space-y-3">
        <CardTitle>{t('accounting.taxes.checks')}</CardTitle>
        <ul className="space-y-2 text-sm">
          {checks.taxes.map((c) => (
            <li key={c.code} className="flex flex-wrap items-center gap-2">
              <Badge tone={c.agrees ? 'good' : 'warning'}>{t(c.agrees ? 'accounting.taxes.agrees' : 'accounting.taxes.differs')}</Badge>
              {t('accounting.taxes.checkTax', { code: c.code, booked: amount(c.booked, currency), issued: amount(c.issued, currency) })}
              {!c.agrees && ` ${t('accounting.taxes.checkGap', { gap: amount(c.gap, currency) })}`}
            </li>
          ))}
          <li>{t('accounting.taxes.checkBase', { base: amount(checks.base, currency), turnover: amount(checks.turnover, currency), gap: amount(checks.base_gap, currency) })}</li>
          {figures.waiting.filter((w) => Number(w.amount) !== 0).map((w) => <li key={w.account_number}>{t(`accounting.taxes.waiting.${w.account_number}`, { amount: amount(w.amount, currency) })}</li>)}
          {figures.drafts > 0 && <li><Badge tone="warning">{t('accounting.taxes.drafts', { count: figures.drafts })}</Badge></li>}
        </ul>
      </section>
      {can && <Close data={data} />}
      {can && (
        <section className="space-y-2">
          <ErrorMessage error={remove.error} />
          <Button variant="danger" disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.taxes.removeConfirm'))) remove.mutate(undefined) }}>{t('accounting.taxes.remove')}</Button>
        </section>
      )}
    </>
  )
}

function Block({ data, block, rows }: { data: TaxReturn; block: (typeof TAX_BLOCKS)[number]; rows: TaxAmount[] }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  if (rows.length === 0) return null
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  return (
    <section className="space-y-3">
      <CardTitle action={<Button aria-expanded={open} aria-label={t('accounting.taxes.linesOf', { name: t(`accounting.taxes.blocks.${block}`) })} onClick={() => setOpen(!open)}>{t('accounting.taxes.lines')}</Button>}>{t(`accounting.taxes.blocks.${block}`)}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr>{(['account', 'tax', 'rate', 'base', 'amount'] as const).map((c, i) => <th key={c} className={i < 2 ? 'py-2 pr-3 text-left' : 'px-2 py-2 text-right'}>{t(`accounting.taxes.columns.${c}`)}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.account_number}-${r.code}-${r.rate}`} className="border-t">
                <td className="py-2 pr-3">{r.account_number} {r.account_label}</td>
                <td className="py-2 pr-3">{r.code || t('accounting.taxes.noDetail')}</td>
                <td className={cell}>{r.rate !== null && `${Number(r.rate).toLocaleString('fr-FR')} %`}</td>
                <td className={cell}>{r.base !== null && figure(r.base, decimalsOf(r.base))}</td>
                <td className={cell}>{figure(r.amount, decimalsOf(r.amount))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && <TaxLines id={data.id} block={block} currency={data.currency} />}
    </section>
  )
}

function TaxLines({ id, block, currency }: { id: string; block: string; currency: string }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const found = useHereQuery<TaxLinePage>(`accounting/tax-returns/${id}/lines?block=${block}&page=${page}`)
  return (
    <>
      <ErrorMessage error={found.error} />
      <ul className="divide-y text-sm">
        {found.data?.results.map((l) => (
          <li key={l.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span>{showDates(l.entry_date)} · <Link className="underline" to={`/ecritures/${l.entry_id}`}>{l.reference}</Link> {l.label} {l.earlier && <Badge tone="info">{showDates(t('accounting.taxes.earlier', { date: l.document_date }))}</Badge>}</span>
            <span className="tabular-nums">{amount(l.amount, currency)}</span>
          </li>
        ))}
      </ul>
      {(page > 1 || found.data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!found.data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </>
  )
}

function Close({ data }: { data: TaxReturn }) {
  const { t } = useTranslation()
  const close = useOrgMutation<TaxReturn, Record<string, string>>((v) => ({ path: `accounting/tax-returns/${data.id}/close`, here: true, body: { version: data.version, note: v.note } }))
  const differs = data.figures.checks.taxes.some((c) => !c.agrees)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.taxes.closeTitle')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.taxes.closeHelp')}</p>
      <Form pending={close.isPending || data.figures.drafts > 0} error={close.error} submit={t('accounting.taxes.close')} onSubmit={(v) => { if (window.confirm(t('accounting.taxes.closeConfirm'))) close.mutate(v) }}>
        <Field name="note" label={t(differs ? 'accounting.taxes.noteRequired' : 'accounting.taxes.note')} maxLength={500} required={differs} />
      </Form>
    </section>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { count, figure, percent, PROGRAM_TONES, type Program, type Rules, type Simulation } from './loyalty'
import { LoyaltyDraftForm } from './LoyaltyDraftForm'
import { CrmPage } from './shared'

/** Règles, niveaux et règlement : on prépare, on simule, puis on publie à une date. */
export function LoyaltyProgramPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const found = useHereQuery<Program>('crm/loyalty/program')
  const prepare = useOrgMutation<Program, void>(() => ({ path: 'crm/loyalty/program', here: true }))
  const p = found.data
  return (
    <CrmPage title={p?.name || t('menu.crm.program')} subtitle={t('loyaltyProgram.help')} loading={found.isPending && !!establishmentId} error={found.error}
      actions={p && !p.draft && <Button variant="primary" disabled={prepare.isPending} onClick={() => prepare.mutate()}>{t(p.current ? 'loyaltyProgram.change' : 'loyaltyProgram.prepare')}</Button>}>
      {p && (
        <>
          <p className="flex flex-wrap items-center gap-3">
            <Badge tone={PROGRAM_TONES[p.state]}>{t(`loyaltyProgram.states.${p.state}`)}</Badge>
            <span>{t('loyalty.members', { count: p.members })}</span>
            {p.ends_on && <span>{t('loyaltyProgram.endsOn', { date: showDates(p.ends_on) })}</span>}
          </p>
          <ErrorMessage error={prepare.error} />
          {!p.current && !p.draft && p.upcoming.length === 0 && <p>{t('loyaltyProgram.none')}</p>}
          {p.draft && <Draft key={p.draft.version} program={p} draft={p.draft} />}
          {p.current && <Shown program={p} rules={p.current} title={t('loyaltyProgram.current', { number: p.current.number })} />}
          {p.upcoming.map((row) => <Shown key={row.number} program={p} rules={row} title={t('loyaltyProgram.upcoming', { number: row.number, date: showDates(row.valid_from ?? '') })} />)}
          <Houses program={p} />
          {(p.current || p.upcoming.length > 0) && <End program={p} />}
        </>
      )}
    </CrmPage>
  )
}

function Draft({ program, draft }: { program: Program; draft: Rules }) {
  const { t } = useTranslation()
  const [dirty, setDirty] = useState(false)
  const body = { version: draft.version }
  const publish = useOrgMutation<Program, { valid_from: string }>((v) => ({ path: 'crm/loyalty/program/publish', here: true, body: { ...body, ...v } }))
  const discard = useOrgMutation<Program, void>(() => ({ path: 'crm/loyalty/program/draft', method: 'DELETE', here: true, body }))
  return (
    <section className="space-y-6">
      <CardTitle action={<Button disabled={discard.isPending} onClick={() => { if (window.confirm(t('loyaltyProgram.discardConfirm'))) discard.mutate() }}>{t('loyaltyProgram.discard')}</Button>}>{t('loyaltyProgram.draft')}</CardTitle>
      {!program.current && <p>{t('loyaltyProgram.examples')}</p>}
      <LoyaltyDraftForm program={program} draft={draft} onDirty={() => setDirty(true)} />
      <ErrorMessage error={discard.error} />
      {dirty ? <p role="status">{t('loyaltyProgram.saveFirst')}</p> : (
        <>
          <Cost rules={draft} />
          <div className="space-y-3">
            <h3 className="font-semibold">{t('loyaltyProgram.publishTitle')}</h3>
            <p className="text-sm text-neutral-600">{t('loyaltyProgram.publishHelp')}</p>
            <Form pending={publish.isPending} error={publish.error} submit={t('loyaltyProgram.publish')} onSubmit={(v) => { if (window.confirm(t('loyaltyProgram.publishConfirm'))) publish.mutate({ valid_from: v.valid_from }) }}>
              <Field name="valid_from" type="date" required label={t('loyaltyProgram.validFrom')} />
            </Form>
          </div>
        </>
      )}
    </section>
  )
}

/** Ce que rendrait chaque niveau, et ce que cela aurait coûté sur douze mois (8.3). */
function Cost({ rules }: { rules: Rules }) {
  const { t } = useTranslation()
  const { data, error } = useHereQuery<Simulation>('crm/loyalty/program/simulation')
  return (
    <div className="space-y-3">
      <h3 className="font-semibold">{t('loyaltyProgram.cost')}</h3>
      <ErrorMessage error={error} />
      {data && (
        <>
          <p>{data.establishments ? t('loyaltyProgram.sales', { count: data.establishments, amount: figure(data.sales), currency: data.currency }) : t('loyaltyProgram.noHouse')}</p>
          <table className="w-full text-sm">
            <thead><tr className="text-left"><th scope="col">{t('loyalty.level')}</th><th scope="col" className="text-right">{t('loyaltyProgram.gives')}</th><th scope="col" className="text-right">{t('loyaltyProgram.ifAll', { currency: data.currency })}</th></tr></thead>
            <tbody>{data.levels.map((row, i) => <tr key={row.key} className="border-t"><th scope="row" className="py-1 text-left font-normal">{rules.levels[i]?.name.fr}</th><td className="text-right tabular-nums">{percent(row.percent)}</td><td className="text-right tabular-nums">{figure(row.cost)}</td></tr>)}</tbody>
          </table>
        </>
      )}
    </div>
  )
}

function Shown({ program, rules, title }: { program: Program; rules: Rules; title: string }) {
  const { t } = useTranslation()
  const names = new Map(program.families.map((f) => [f.code, f.name]))
  return (
    <section className="space-y-4">
      <CardTitle>{title}</CardTitle>
      <p>{t('loyaltyProgram.earn', { points: figure(rules.base_rate), currency: rules.currency, value: figure(rules.point_value) })}</p>
      <p>{t('loyaltyProgram.on', { names: rules.families.map((f) => names.get(f) ?? f).join(', ') })}</p>
      {(rules.exclude_events || rules.excluded_sources.length > 0) && <p>{t('loyaltyProgram.not', { names: [...(rules.exclude_events ? [t('loyaltyProgram.events')] : []), ...rules.excluded_sources.map((s) => t('loyaltyProgram.nightsBy', { source: t(`segments.values.sources.${s}`) }))].join(', ') })}</p>}
      <p>{t('loyaltyProgram.expires', { count: rules.expiry_months })} {t('loyaltyProgram.over', { points: count(rules.approval_over) })}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left"><th scope="col">{t('loyalty.level')}</th><th scope="col">{t('loyaltyProgram.condition')}</th><th scope="col" className="text-right">{t('loyaltyProgram.multiplier')}</th><th scope="col" className="text-right">{t('loyaltyProgram.gives')}</th></tr></thead>
          <tbody>
            {rules.levels.map((l, i) => (
              <tr key={l.key} className="border-t align-top">
                <th scope="row" className="py-2 pr-3 text-left font-medium">{l.name.fr}<span className="block text-xs font-normal text-neutral-600">{l.benefits.fr.join(', ')}</span></th>
                <td className="py-2">{i ? [l.nights && t('loyalty.nights', { count: l.nights }), l.points && t('loyalty.points', { count: l.points, n: count(l.points) })].filter(Boolean).join(t('loyalty.or')) : t('loyaltyProgram.onJoining')}</td>
                <td className="py-2 text-right tabular-nums">× {figure(l.multiplier)}</td><td className="py-2 text-right tabular-nums">{rules.returns[i] && percent(rules.returns[i].percent)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details><summary className="cursor-pointer font-medium">{t('loyalty.termsOf', { number: rules.number })}</summary><p className="mt-2 text-sm whitespace-pre-wrap">{rules.terms.fr}</p></details>
    </section>
  )
}

function Houses({ program }: { program: Program }) {
  const { t } = useTranslation()
  const move = useOrgMutation<Program, { day: string }>((v) => ({ path: 'crm/loyalty/program/house', here: true, body: { joins: !program.here, day: v.day } }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('loyaltyProgram.houses')}</CardTitle>
      {program.houses.length === 0 && <p>{t('loyaltyProgram.noHouse')}</p>}
      <ul className="divide-y">{program.houses.map((h) => <li key={`${h.establishment_id}${h.joined_on}`} className="py-2"><strong>{h.establishment}</strong> · {t(h.left_on ? 'loyaltyProgram.fromTo' : 'loyaltyProgram.from', { from: showDates(h.joined_on), to: showDates(h.left_on ?? '') })}</li>)}</ul>
      <p className="text-sm text-neutral-600">{t(program.here ? 'loyaltyProgram.leaveHelp' : 'loyaltyProgram.joinHelp')}</p>
      <Form key={String(program.here)} pending={move.isPending} error={move.error} submit={t(program.here ? 'loyaltyProgram.leave' : 'loyaltyProgram.join')} onSubmit={(v) => move.mutate({ day: v.day })}>
        <Field name="day" type="date" required label={t(program.here ? 'loyaltyProgram.lastDay' : 'loyaltyProgram.firstDay')} />
      </Form>
    </section>
  )
}

function End({ program }: { program: Program }) {
  const { t } = useTranslation()
  const end = useOrgMutation<Program, { ends_on: string | null }>((body) => ({ path: 'crm/loyalty/program/end', here: true, body }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('loyaltyProgram.end')}</CardTitle>
      {program.ends_on ? (
        <>
          <p>{t('loyaltyProgram.endsOn', { date: showDates(program.ends_on) })}</p>
          <ErrorMessage error={end.error} />
          <Button disabled={end.isPending} onClick={() => end.mutate({ ends_on: null })}>{t('loyaltyProgram.goOn')}</Button>
        </>
      ) : (
        <>
          <p className="text-sm text-neutral-600">{t('loyaltyProgram.endHelp')}</p>
          <Form pending={end.isPending} error={end.error} submit={t('loyaltyProgram.stop')} onSubmit={(v) => { if (window.confirm(t('loyaltyProgram.stopConfirm'))) end.mutate({ ends_on: v.ends_on }) }}>
            <Field name="ends_on" type="date" required label={t('loyaltyProgram.lastDay')} />
          </Form>
        </>
      )}
    </section>
  )
}

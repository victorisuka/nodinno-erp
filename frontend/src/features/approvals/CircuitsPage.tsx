import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { size } from './size'

type Kind = components['schemas']['CircuitKind']
type Circuit = components['schemas']['Circuit']
/** Tranche en cours de saisie : le montant reste le texte tapé. */
type Draft = { key: number; upTo: string; steps: string[] }

/** E146 : circuits d'approbation, pour l'organisation puis par établissement (Achats, 6.1). */
export function CircuitsPage() {
  const { t } = useTranslation()
  const kinds = useOrgQuery<Kind[]>('approval-policies')
  return (
    <AdminPage title={t('menu.approvals.circuits')} subtitle={t('circuits.help')} loading={kinds.isPending} error={kinds.error}>
      {kinds.data?.length === 0 && <p>{t('circuits.noKind')}</p>}
      {kinds.data?.map((kind) => kind.circuits.map((circuit) => (
        <CircuitSection key={`${kind.kind}-${circuit.establishment_id}`} kind={kind} circuit={circuit} />
      )))}
    </AdminPage>
  )
}

function CircuitSection({ kind, circuit }: { kind: Kind; circuit: Circuit }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const save = useOrgMutation<Kind[], { tiers: Circuit['tiers'] }>(
    ({ tiers }) => ({ path: `approval-policies/${kind.kind}`, method: 'PUT', body: { establishment_id: circuit.establishment_id, version: circuit.version, tiers } }),
    () => setEditing(false),
  )
  const place = circuit.establishment_name || t('circuits.everywhere')
  const own = circuit.tiers.length > 0
  const general = kind.circuits[0]
  const start = own ? circuit.tiers : general.currency === circuit.currency ? general.tiers : []
  return (
    <section className="space-y-4">
      <CardTitle action={circuit.editable && !editing && (
        <div className="flex flex-wrap gap-2">
          <Button aria-label={t('circuits.editNamed', { name: place })} onClick={() => setEditing(true)}>{t(own ? 'circuits.edit' : 'circuits.set')}</Button>
          {own && circuit.establishment_id && (
            <Button disabled={save.isPending} onClick={() => save.mutate({ tiers: [] })}>{t('circuits.useGeneral')}</Button>
          )}
        </div>
      )}>
        {t(kind.label)} · {place}
      </CardTitle>
      {editing
        ? <Editor kind={kind} currency={circuit.currency} start={start} pending={save.isPending} error={save.error}
            onSave={(tiers) => save.mutate({ tiers })} onCancel={() => { setEditing(false); save.reset() }} />
        : <>
            {own ? <Tiers kind={kind} circuit={circuit} /> : <p>{t(circuit.establishment_id && general.tiers.length ? 'circuits.inherits' : 'circuits.none')}</p>}
            <ErrorMessage error={save.error} />
          </>}
    </section>
  )
}

const roleOf = (kind: Kind, id: string) => kind.roles.find((role) => role.id === id)

/** Une dernière étape dont le plafond est trop bas laisserait des pièces sans réponse. */
function shortLimit(kind: Kind, steps: string[], upTo: string | null) {
  const role = roleOf(kind, steps[steps.length - 1])
  if (!role || role.limit === null) return null
  return upTo === null || Number(upTo) > Number(role.limit) ? role : null
}

function Tiers({ kind, circuit }: { kind: Kind; circuit: Circuit }) {
  const { t } = useTranslation()
  return (
    <ul className="divide-y">
      {circuit.tiers.map((tier, index) => (
        <li key={index} className="space-y-1 py-2">
          <p>
            <strong>{tier.up_to ? t('circuits.upTo', { amount: size(tier.up_to, circuit.currency, t) }) : t(index ? 'circuits.beyond' : circuit.currency ? 'circuits.any' : 'circuits.anyCount')}</strong>
            {' : '}{tier.steps.map((id) => roleOf(kind, id)?.name ?? t('circuits.lostRole')).join(' → ')}
          </p>
          <Warning kind={kind} steps={tier.steps} upTo={tier.up_to} currency={circuit.currency} />
        </li>
      ))}
    </ul>
  )
}

function Warning({ kind, steps, upTo, currency }: { kind: Kind; steps: string[]; upTo: string | null; currency: string }) {
  const { t } = useTranslation()
  const role = shortLimit(kind, steps, upTo)
  return role && <p className="rounded border border-amber-400 bg-amber-50 p-2 text-sm">{t('circuits.shortLimit', { role: role.name, limit: size(role.limit, currency, t) })}</p>
}

const number = (text: string) => text.replace(/\s/g, '').replace(',', '.')

function Editor({ kind, currency, start, pending, error, onSave, onCancel }: {
  kind: Kind; currency: string; start: Circuit['tiers']; pending: boolean; error: unknown
  onSave: (tiers: Circuit['tiers']) => void; onCancel: () => void
}) {
  const { t } = useTranslation()
  const [next, setNext] = useState(start.length || 1)
  // La dernière tranche n'a jamais de montant : elle couvre tout le reste.
  const [tiers, setTiers] = useState<Draft[]>(() => start.length
    ? start.map((tier, key) => ({ key, upTo: tier.up_to ? String(Number(tier.up_to)) : '', steps: tier.steps }))
    : [{ key: 0, upTo: '', steps: [''] }])
  const change = (key: number, values: Partial<Draft>) => setTiers(tiers.map((tier) => (tier.key === key ? { ...tier, ...values } : tier)))
  function add() {
    setTiers([...tiers.slice(0, -1), { key: next, upTo: '', steps: [''] }, tiers[tiers.length - 1]])
    setNext(next + 1)
  }
  if (kind.roles.length === 0) return <><p>{t('circuits.noRole')}</p><Button onClick={onCancel}>{t('common.cancel')}</Button></>
  return (
    <form className="space-y-4" onSubmit={(event) => {
      event.preventDefault()
      onSave(tiers.map((tier, i) => ({ up_to: i === tiers.length - 1 ? null : number(tier.upTo), steps: tier.steps })))
    }}>
      {tiers.map((tier, index) => {
        const last = index === tiers.length - 1
        const title = last ? t(index ? 'circuits.beyond' : currency ? 'circuits.any' : 'circuits.anyCount') : t('circuits.tier', { number: index + 1 })
        return (
          <fieldset key={tier.key} className="min-w-0 space-y-3 rounded border border-neutral-200 p-3">
            <legend className="px-1 font-semibold">{title}</legend>
            {!last && (
              <Field label={t(currency ? 'circuits.upToField' : 'circuits.upToPeople', { currency })} inputMode="decimal" value={tier.upTo} required
                onChange={(e) => change(tier.key, { upTo: e.target.value })} />
            )}
            {tier.steps.map((id, position) => (
              <div key={position} className="flex flex-wrap items-end gap-2">
                <Select label={t('circuits.stepField', { position: position + 1 })} value={id} required
                  onChange={(e) => change(tier.key, { steps: tier.steps.map((old, i) => (i === position ? e.target.value : old)) })}>
                  <option value="" disabled>{t('circuits.choose')}</option>
                  {kind.roles.map((role) => (
                    <option key={role.id} value={role.id}>
                      {role.name} ({role.limit === null ? t('circuits.unlimited') : t('circuits.limit', { limit: size(role.limit, currency, t) })})
                    </option>
                  ))}
                  {id && !roleOf(kind, id) && <option value={id}>{t('circuits.lostRole')}</option>}
                </Select>
                {tier.steps.length > 1 && <Button onClick={() => change(tier.key, { steps: tier.steps.filter((_, i) => i !== position) })}>{t('circuits.removeStep', { position: position + 1 })}</Button>}
              </div>
            ))}
            <Warning kind={kind} steps={tier.steps} upTo={last ? null : number(tier.upTo) || '0'} currency={currency} />
            <div className="flex flex-wrap gap-2">
              {tier.steps.length < 5 && <Button onClick={() => change(tier.key, { steps: [...tier.steps, ''] })}>{t('circuits.addStep')}</Button>}
              {!last && <Button onClick={() => setTiers(tiers.filter((other) => other.key !== tier.key))}>{t('circuits.removeTier')}</Button>}
            </div>
          </fieldset>
        )
      })}
      {tiers.length < 10 && <Button onClick={add}>{t('circuits.addTier')}</Button>}
      <ErrorMessage error={error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={pending}>{t('circuits.save')}</Button>
        <Button onClick={onCancel}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { count, whole } from './loyalty'

type Offer = components['schemas']['LoyaltyOffer']
type Member = components['schemas']['LoyaltyOfferMember']
type Hold = components['schemas']['LoyaltyHold']

/**
 * Utiliser les points d'un membre sur une part d'addition ou un folio (8.4) : choisir le membre,
 * réserver, puis vérifier que c'est bien lui. La remise s'inscrit alors ; les points partent avec
 * la facture. `onDone` : la note a changé.
 */
export function PointsPanel({ context, target, onDone }: { context: Hold['context']; target: string; onDone: () => void }) {
  const { t } = useTranslation()
  const [typed, setTyped] = useState('')
  const [search, setSearch] = useState('')
  const [chosen, setChosen] = useState<Member | null>(null)
  const [held, setHeld] = useState<Hold | null>(null)
  const query = new URLSearchParams({ context, ref: target, search })
  // Une remise en cours de confirmation garde son écran : la note va changer dessous.
  const offer = useHereQuery<Offer>(`crm/loyalty/holds?${query}`, !held)
  const release = useOrgMutation<Hold, string>((id) => ({ path: `crm/loyalty/holds/${id}/release`, here: true }), () => { setHeld(null); onDone() })
  const data = offer.data
  if (held) return <Confirm hold={held} onDone={onDone} onGiveUp={() => release.mutate(held.id)} />
  if (!data) return offer.error ? <ErrorMessage error={offer.error} /> : <Loading />
  if (data.hold) {
    const { hold } = data
    return (
      <div className="space-y-3">
        <p>{t('points.written', { points: count(hold.points), value: amount(hold.amount, hold.currency), member: hold.member })}</p>
        <p className="text-sm text-neutral-600">{t('points.until')}</p>
        <ErrorMessage error={release.error} />
        <Button className="min-h-11" disabled={release.isPending} onClick={() => release.mutate(hold.id)}>{t('points.remove')}</Button>
      </div>
    )
  }
  const member = chosen ?? (data.fixed_customer ? data.members[0] : undefined)
  if (member) return <Amount key={member.id} member={member} currency={data.currency} context={context} target={target} onHeld={setHeld} onBack={data.fixed_customer ? undefined : () => setChosen(null)} />
  if (data.fixed_customer) return <p>{t('points.payerNotMember')}</p>
  return (
    <div className="space-y-3">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setSearch(typed.trim()) }}>
        <Field className="grow" label={t('points.find')} required minLength={3} maxLength={100} value={typed} onChange={(e) => setTyped(e.target.value)} />
        <Button type="submit" className="min-h-11">{t('points.search')}</Button>
      </form>
      {search && data.members.length === 0 && <p role="status">{t('points.nobody')}</p>}
      <ul className="space-y-2">
        {data.members.map((m) => (
          <li key={m.id}><button type="button" className="min-h-11 w-full rounded border border-neutral-300 px-3 py-2 text-left hover:bg-neutral-50" onClick={() => setChosen(m)}><strong>{m.customer}</strong> · {m.level} · {t('points.available', { count: m.available, n: count(m.available) })}</button></li>
        ))}
      </ul>
    </div>
  )
}

function Amount({ member, currency, context, target, onHeld, onBack }: { member: Member; currency: string; context: Hold['context']; target: string; onHeld: (hold: Hold) => void; onBack?: () => void }) {
  const { t } = useTranslation()
  const [points, setPoints] = useState(member.most ? String(member.most) : '')
  const hold = useOrgMutation<Hold, void>(() => ({ path: 'crm/loyalty/holds', here: true, body: { account_id: member.id, context, ref: target, points: whole(points) } }), onHeld)
  const wanted = whole(points) ?? 0
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); hold.mutate() }}>
      <p><strong>{member.customer}</strong> · {member.level} · {t('points.available', { count: member.available, n: count(member.available) })}</p>
      {member.mine ? <p role="status">{t('loyalty.mine')}</p> : member.most === 0 ? <p role="status">{t('points.nothing')}</p> : (
        <>
          <Field label={t('points.howMany', { count: member.most, n: count(member.most) })} type="number" inputMode="numeric" min={1} max={member.most} step={1} required value={points} onChange={(e) => setPoints(e.target.value)} />
          <p>{t('points.gives', { value: amount((wanted * Number(member.point_value)).toFixed(4), currency) })}</p>
        </>
      )}
      <ErrorMessage error={hold.error} />
      <div className="flex flex-wrap gap-2">
        {!member.mine && member.most > 0 && <Button type="submit" variant="primary" className="min-h-11" disabled={hold.isPending || !wanted || wanted > member.most}>{t('points.reserve')}</Button>}
        {onBack && <Button className="min-h-11" onClick={onBack}>{t('points.other')}</Button>}
      </div>
    </form>
  )
}

/** Le membre donne le code qu'il a reçu, ou montre une pièce d'identité. */
function Confirm({ hold, onDone, onGiveUp }: { hold: Hold; onDone: () => void; onGiveUp: () => void }) {
  const { t } = useTranslation()
  const [code, setCode] = useState('')
  const [way, setWay] = useState<'sms' | 'email' | null>(null)
  // Le code ne change pas la note : les écrans ouverts ne se rechargent pas.
  const send = useOrgMutation<{ way: 'sms' | 'email' }, void>(() => ({ path: `crm/loyalty/holds/${hold.id}/code`, here: true, reads: true }), (said) => setWay(said.way))
  const confirm = useOrgMutation<Hold, { proof: Hold['proof']; code?: string }>((body) => ({ path: `crm/loyalty/holds/${hold.id}/confirm`, here: true, body }), onDone)
  const busy = send.isPending || confirm.isPending
  return (
    <div className="space-y-4">
      <p>{t('points.held', { points: count(hold.points), value: amount(hold.amount, hold.currency), member: hold.member })}</p>
      <p className="font-medium">{t('points.prove')}</p>
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" className="min-h-11" disabled={busy} onClick={() => confirm.mutate({ proof: 'piece_identite' })}>{t('points.sawPaper')}</Button>
        {hold.sends_code && <Button className="min-h-11" disabled={busy} onClick={() => send.mutate()}>{t(way ? 'points.sendAgain' : 'points.sendCode')}</Button>}
      </div>
      {way && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); confirm.mutate({ proof: 'code', code }) }}>
          <Field className="grow" label={t(`points.codeBy.${way}`)} inputMode="numeric" autoComplete="off" pattern="\s*[0-9]{6}\s*" maxLength={8} required value={code} onChange={(e) => setCode(e.target.value)} />
          <Button type="submit" className="min-h-11" disabled={busy}>{t('points.checkCode')}</Button>
        </form>
      )}
      <ErrorMessage error={confirm.error ?? send.error} />
      <Button className="min-h-11" disabled={busy} onClick={onGiveUp}>{t('points.giveUp')}</Button>
    </div>
  )
}

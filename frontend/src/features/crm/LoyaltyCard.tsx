import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { ACCOUNT_TONES, count, METHODS, type Account, type Membership } from './loyalty'

/** Le compte du client, ou l'adhésion après lecture du règlement (RG-FID-01). */
export function LoyaltyCard({ customerId }: { customerId: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [joining, setJoining] = useState(false)
  const { data } = useHereQuery<Membership>(`crm/loyalty/customers/${customerId}`, canHere('loyalty_account.view'))
  if (!data || (!data.account && (!data.open || data.reason))) return null
  const { account } = data
  return (
    <section className="space-y-3">
      <CardTitle>{data.program}</CardTitle>
      {account ? (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <strong>{account.level}</strong><span>{t('loyalty.points', { count: account.balance, n: count(account.balance) })}</span><span className="tabular-nums">{account.number}</span>
          {account.status !== 'actif' && <Badge tone={ACCOUNT_TONES[account.status]}>{t(`loyalty.statuses.${account.status}`)}</Badge>}
          <Link className="underline" to={`/fidelite/${account.id}`}>{t('loyalty.open')}</Link>
        </p>
      ) : (
        <>
          {!joining && <p>{t('loyalty.notMember')}</p>}
          {canHere('loyalty_account.create') && !joining && <Button onClick={() => setJoining(true)}>{t('loyalty.join')}</Button>}
          {joining && <Join customerId={customerId} found={data} onClose={() => setJoining(false)} />}
        </>
      )}
    </section>
  )
}

function Join({ customerId, found, onClose }: { customerId: string; found: Membership; onClose: () => void }) {
  const { t } = useTranslation()
  const [method, setMethod] = useState<(typeof METHODS)[number]>('tablette')
  const [agreed, setAgreed] = useState(false)
  const join = useOrgMutation<Account, void>(() => ({ path: 'crm/loyalty/accounts', here: true, body: { customer_id: customerId, method, terms_number: found.terms_number } }), onClose)
  const english = found.language === 'en' && !!found.terms?.en
  return (
    <div className="space-y-4">
      <p>{t('loyalty.free')}</p>
      <div tabIndex={0} role="region" aria-label={t('loyalty.termsOf', { number: found.terms_number })} lang={english ? 'en' : 'fr'} className="max-h-72 overflow-y-auto rounded border border-neutral-300 bg-white p-3 text-sm whitespace-pre-wrap">{english ? found.terms?.en : found.terms?.fr}</div>
      <Select label={t('loyalty.how')} value={method} onChange={(e) => setMethod(e.target.value as typeof method)}>
        {METHODS.map((m) => <option key={m} value={m}>{t(`loyalty.methods.${m}`)}</option>)}
      </Select>
      <label className="flex min-h-11 items-center gap-2"><input type="checkbox" className="size-5" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /> {t('loyalty.agreed')}</label>
      <ErrorMessage error={join.error} />
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" disabled={!agreed || join.isPending} onClick={() => join.mutate()}>{t('loyalty.confirmJoin')}</Button>
        <Button onClick={onClose}>{t('common.cancel')}</Button>
      </div>
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, ErrorMessage, Field, LinkButton, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { ACCOUNT_TONES, count, type AccountRow } from './loyalty'
import type { Page } from './model'
import { CrmPage, Pager } from './shared'

/** Membres du programme, cherchés par numéro, nom ou téléphone. */
export function LoyaltyPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<AccountRow>>(`crm/loyalty/accounts?${new URLSearchParams({ page: String(page), search })}`)
  return (
    <CrmPage title={t('menu.crm.loyalty')} subtitle={t('loyalty.listHelp')}
      actions={canHere('loyalty_program.manage') && <LinkButton to="/programme-fidelite">{t('menu.crm.program')}</LinkButton>}>
      <Field label={t('loyalty.search')} type="search" maxLength={100} value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} />
      {list.isPending && <Loading />}
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t(search ? 'loyalty.noMatch' : 'loyalty.none')}</p>}
      {!!list.data?.results.length && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="pb-2 text-left">{t('loyalty.members', { count: list.data.count })}</caption>
            <thead>
              <tr className="text-left"><th scope="col">{t('loyalty.member')}</th><th scope="col">{t('loyalty.level')}</th><th scope="col" className="text-right">{t('loyalty.balance')}</th><th scope="col">{t('loyalty.since')}</th></tr>
            </thead>
            <tbody>
              {list.data.results.map((row) => (
                <tr key={row.id} className="border-t">
                  <th scope="row" className="py-2 font-normal">
                    <Link className="font-medium underline" to={`/fidelite/${row.id}`}>{row.customer || t('loyalty.anonymous')}</Link>{' '}
                    {row.status !== 'actif' && <Badge tone={ACCOUNT_TONES[row.status]}>{t(`loyalty.statuses.${row.status}`)}</Badge>}
                    <span className="block text-xs text-neutral-600 tabular-nums">{row.number}</span>
                  </th>
                  <td>{row.level}</td><td className="text-right tabular-nums">{count(row.balance)}</td><td>{showDates(row.joined_on)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </CrmPage>
  )
}

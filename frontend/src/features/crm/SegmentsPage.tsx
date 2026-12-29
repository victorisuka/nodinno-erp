import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { moment, type Page } from './model'
import { SEGMENT_TONES, sentence, type Options, type SegmentRow } from './segments'
import { CrmPage, Pager } from './shared'

/** Segments : leur taille, ce qui change, et des points de départ (E239). */
export function SegmentsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<SegmentRow>>(`crm/segments?${new URLSearchParams({ page: String(page), ...(status && { status }) })}`)
  const creates = canHere('segment.create')
  return (
    <CrmPage title={t('menu.crm.segments')} subtitle={t('segments.help')} loading={list.isPending && !!establishmentId} error={list.error}
      actions={creates && <LinkButton variant="primary" to="/segments/nouveau">{t('segments.new')}</LinkButton>}>
      <section className="space-y-4">
        <Select label={t('segments.show')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('segments.current')}</option>
          {(['brouillon', 'actif', 'archive'] as const).map((s) => <option key={s} value={s}>{t(`segments.statuses.${s}`)}</option>)}
        </Select>
        {list.data?.results.length === 0 && <p>{t('segments.none')}</p>}
        {!!list.data?.results.length && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left">
                  <th scope="col">{t('segments.name')}</th><th scope="col" className="text-right">{t('segments.size')}</th>
                  <th scope="col" className="text-right">{t('segments.trend')}</th><th scope="col" className="text-right">{t('segments.lists')}</th>
                  <th scope="col" className="pl-4">{t('segments.countedAt')}</th>
                </tr>
              </thead>
              <tbody>
                {list.data.results.map((row) => (
                  <tr key={row.id} className="border-t">
                    <th scope="row" className="py-2 font-normal">
                      <Link className="font-medium underline" to={`/segments/${row.id}`}>{row.name}</Link>{' '}
                      {row.status !== 'actif' && <Badge tone={SEGMENT_TONES[row.status]}>{t(`segments.states.${row.status}`)}</Badge>}
                      <span className="block text-xs text-neutral-600">{row.establishment || t('segments.wholeGroup')}</span>
                    </th>
                    <td className="text-right font-semibold tabular-nums">{row.size ?? '–'}</td>
                    <td className="text-right tabular-nums">{row.status === 'actif' ? t('segments.moves', { entered: row.entered, left: row.left }) : '–'}</td>
                    <td className="text-right tabular-nums">{row.lists}</td>
                    <td className="pl-4 whitespace-nowrap">{row.counted_at ? moment(row.counted_at) : '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
      </section>
      {creates && <Provided />}
    </CrmPage>
  )
}

function Provided() {
  const { t } = useTranslation()
  const options = useHereQuery<Options>('crm/segments/options')
  if (!options.data) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('segments.providedTitle')}</CardTitle>
      {!options.data.assessed && <p>{t('segments.assess')}</p>}
      <p className="text-sm text-neutral-600">{t('segments.providedHelp')}</p>
      <ul className="divide-y">
        {options.data.provided.map((row) => (
          <li key={row.code} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span><strong>{t(`segments.provided.${row.code}`)}</strong><span className="block text-sm text-neutral-600">{sentence(row.rule, {}, options.data.currency, t)}</span></span>
            <LinkButton to={`/segments/nouveau?modele=${row.code}`} aria-label={t('segments.useOne', { name: t(`segments.provided.${row.code}`) })}>{t('segments.use')}</LinkButton>
          </li>
        ))}
      </ul>
    </section>
  )
}

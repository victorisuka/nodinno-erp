import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, CardTitle, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { ComplaintLine } from './ComplaintLine'
import { LIVE, type ComplaintRow } from './complaints'
import type { Page } from './model'
import { CrmPage, Pager } from './shared'

const VIEWS = ['live', 'late', 'done'] as const

/** Réclamations (E248) : une colonne par étape, la plus pressée d'abord. */
export function ComplaintsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [state, setState] = useState<string>('live')
  const [mine, setMine] = useState(false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({
    page: String(page), page_size: state === 'live' ? '100' : '25', state,
    ...(mine && { mine: 'true' }), ...(search.trim() && { search: search.trim() }),
  })
  const list = useHereQuery<Page<ComplaintRow>>(`crm/complaints?${query}`)
  const rows = list.data?.results ?? []
  const change = (run: () => void) => { run(); setPage(1) }
  return (
    <CrmPage title={t('menu.crm.complaints')} subtitle={canHere('complaint.handle') ? undefined : t('complaints.onlyMine')} loading={list.isPending && !!establishmentId} error={list.error}
      actions={canHere('complaint.create') && <LinkButton variant="primary" to="/reclamations/nouvelle">{t('complaints.new')}</LinkButton>}>
      <div className="form-grid">
        <Select label={t('complaints.show')} value={state} onChange={(e) => change(() => setState(e.target.value))}>
          {VIEWS.map((v) => <option key={v} value={v}>{t(`complaints.views.${v}`)}</option>)}
        </Select>
        <Field label={t('complaints.search')} value={search} autoComplete="off" onChange={(e) => change(() => setSearch(e.target.value))} />
        {canHere('complaint.handle') && (
          <label className="flex min-h-11 items-center gap-3 self-end"><input type="checkbox" className="size-5" checked={mine} onChange={(e) => change(() => setMine(e.target.checked))} /> {t('complaints.mine')}</label>
        )}
      </div>
      {list.data && rows.length === 0 && <p>{t(`complaints.none.${state}`)}</p>}
      {rows.length > 0 && (state === 'live' ? (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
          {LIVE.map((status) => {
            const here = rows.filter((r) => r.status === status)
            return (
              <section key={status}>
                <CardTitle action={<Badge>{here.length}</Badge>}>{t(`complaints.statuses.${status}`)}</CardTitle>
                {here.length === 0 && <p className="text-sm text-neutral-600">{t('complaints.emptyColumn')}</p>}
                <ul className="divide-y">{here.map((row) => <ComplaintLine key={row.id} row={row} />)}</ul>
              </section>
            )
          })}
        </div>
      ) : <ul className="divide-y">{rows.map((row) => <ComplaintLine key={row.id} row={row} status />)}</ul>)}
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </CrmPage>
  )
}

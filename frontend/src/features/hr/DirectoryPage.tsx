import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, type Paginated } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Picture } from '@/features/maintenance/shared'
import { showDates } from '@/lib/dates'
import { fullName, phase, useOptions, type EmployeeRow, type PendingBank } from './model'
import { DepartmentSelect, HrPage } from './shared'

/** E216 : annuaire. Un chef de service n'y trouve que son équipe. */
export function DirectoryPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const options = useOptions()
  const [filters, setFilters] = useState({ q: '', place: '', department: '', position: '', status: 'actif', page: 1 })
  const set = (part: Partial<typeof filters>) => setFilters({ ...filters, page: 1, ...part })
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value).map(([key, value]) => [key, String(value)]))
  const list = useHereQuery<Paginated<EmployeeRow>>(`hr/employees?${query}`)
  const pending = useHereQuery<PendingBank[]>('hr/bank-accounts/pending', canHere('employee.approve_bank'))
  const narrowed = !!(filters.q || filters.place || filters.department || filters.position)
  const departments = options.data?.departments ?? []
  // Rien ne se saisit sans service ni fonction : le premier pas est de les créer.
  const ready = departments.length > 0 && !!options.data?.positions.length
  return (
    <HrPage title={t('menu.hr.directory')} subtitle={t(options.data && !options.data.whole ? 'hr.teamHelp' : 'hr.directoryHelp')}
      loading={list.isPending || options.isPending} error={list.error ?? options.error}
      actions={canHere('employee.create') && ready && <LinkButton variant="primary" to="/salaries/nouveau">{t('hr.newEmployee')}</LinkButton>}>
      {canHere('employee.create') && options.data && !ready && (
        <p className="rounded border border-amber-400 bg-amber-50 p-3">
          {t('hr.startWithLists')} {canHere('hr_config.manage') && <Link className="underline" to="/reglages-rh">{t('hr.openConfig')}</Link>}
        </p>
      )}
      {!!pending.data?.length && (
        <section className="rounded border border-amber-400 bg-amber-50 p-3">
          <h2 className="font-semibold">{t('hr.bank.waiting', { count: pending.data.length })}</h2>
          <ul>{pending.data.map((row) => <li key={row.employee_id}><Link className="underline" to={`/salaries/${row.employee_id}`}>{row.name}</Link></li>)}</ul>
        </section>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Field type="search" label={t('hr.search')} placeholder={t('hr.searchHint')} value={filters.q} onChange={(e) => set({ q: e.target.value })} />
        {(options.data?.establishments.length ?? 0) > 1 && (
          <Select label={t('hr.establishment')} value={filters.place} onChange={(e) => set({ place: e.target.value, department: '' })}>
            <option value="">{t('hr.everywhere')}</option>
            {options.data!.establishments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </Select>
        )}
        {options.data && departments.length > 1 && (
          <DepartmentSelect label={t('hr.department')} value={filters.department} onChange={(e) => set({ department: e.target.value })}
            options={filters.place ? { ...options.data, establishments: options.data.establishments.filter((e) => e.id === filters.place) } : options.data}>
            <option value="">{t('hr.allDepartments')}</option>
          </DepartmentSelect>
        )}
        <Select label={t('hr.position')} value={filters.position} onChange={(e) => set({ position: e.target.value })}>
          <option value="">{t('hr.allPositions')}</option>
          {options.data?.positions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      </div>
      {options.data?.whole && <label className="flex gap-2"><input type="checkbox" checked={filters.status === 'archive'} onChange={(e) => set({ status: e.target.checked ? 'archive' : 'actif' })} /> {t('hr.showArchived')}</label>}
      {list.data?.results.length === 0 && <p>{t(narrowed ? 'hr.noMatch' : filters.status === 'archive' ? 'hr.noArchived' : options.data?.whole ? 'hr.nobody' : 'hr.noTeam')}</p>}
      <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {list.data?.results.map((row) => <Person key={row.id} row={row} several={(options.data?.establishments.length ?? 0) > 1} />)}
      </ul>
      {(filters.page > 1 || list.data?.next) && (
        <div className="flex gap-2">
          <Button disabled={filters.page === 1} onClick={() => set({ page: filters.page - 1 })}>{t('common.previous')}</Button>
          <Button disabled={!list.data?.next} onClick={() => set({ page: filters.page + 1 })}>{t('common.next')}</Button>
        </div>
      )}
    </HrPage>
  )
}

function Person({ row, several }: { row: EmployeeRow; several: boolean }) {
  const { t } = useTranslation()
  const now = row.place && phase(row.place)
  return (
    <li className="flex gap-3 rounded border border-neutral-200 bg-white p-3">
      {row.has_photo
        ? <Picture path={`hr/employees/${row.id}/photo`} alt="" missing="" className="size-12 shrink-0 rounded-full object-cover" />
        : <span aria-hidden="true" className="flex size-12 shrink-0 items-center justify-center rounded-full bg-brand-100 font-semibold text-brand-800">{row.first_name[0]}{row.last_name[0]}</span>}
      <div className="min-w-0 space-y-1">
        <p className="break-words"><Link className="font-semibold underline" to={`/salaries/${row.id}`}>{fullName(row)}</Link> <span className="text-sm text-neutral-600">{row.number}</span></p>
        {row.place && <p className="text-sm">{[row.place.position, row.place.department, several && row.place.establishment].filter(Boolean).join(' · ')}</p>}
        {now === 'coming' && <Badge tone="info">{showDates(t('hr.arrives', { date: row.place!.starts_on }))}</Badge>}
        {now === 'ended' && row.status === 'actif' && <Badge>{showDates(t('hr.leftOn', { date: row.place!.ends_on }))}</Badge>}
        {row.status === 'archive' && <Badge>{t('hr.archived')}</Badge>}
        {row.phone && <p className="text-sm"><a className="underline" href={`tel:${row.phone}`}>{row.phone}</a></p>}
      </div>
    </li>
  )
}

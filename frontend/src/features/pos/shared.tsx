import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Badge, Button, ErrorMessage as CommonError } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import type { Item } from './model'

/** Un conflit de version : l'écran s'est déjà mis à jour, il ne reste qu'à refaire le geste. */
export function ErrorMessage({ error }: { error: unknown }) {
  const { t } = useTranslation()
  const stale = error instanceof ApiError && error.code === 'VERSION_DEPASSEE'
  return <CommonError error={stale ? new ApiError(error.status, error.code, t('pos.order.stale')) : error} />
}

export function ArchivedToggle({ checked, onChange }: { checked: boolean; onChange: (value: boolean) => void }) {
  const { t } = useTranslation()
  return (
    <label className="flex gap-2">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {t('pos.showArchived')}
    </label>
  )
}

/** Modifier, puis archiver ou réactiver : les mêmes commandes pour chaque élément réglable. */
export function RowActions({ path, row, onEdit, children }: {
  path: string
  row: { id: string; name: string; status: string }
  onEdit: () => void
  children?: ReactNode
}) {
  const { t } = useTranslation()
  const active = row.status === 'actif'
  const status = useOrgMutation(() => ({ path: `pos/${path}/${row.id}/${active ? 'archive' : 'reactivate'}`, here: true }))
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {active && <Button aria-label={t('pos.editNamed', { name: row.name })} onClick={onEdit}>{t('pos.edit')}</Button>}
        {children}
        <Button disabled={status.isPending} aria-label={t(active ? 'pos.archiveNamed' : 'pos.reactivateNamed', { name: row.name })}
          onClick={() => status.mutate(undefined)}>{t(active ? 'pos.archive' : 'pos.reactivate')}</Button>
      </div>
      <ErrorMessage error={status.error} />
    </div>
  )
}

/** Cases à cocher d'une liste ; la sélection appartient à l'écran. */
export function CheckList({ legend, help, options, value, onChange }: {
  legend: string
  help?: string
  options: { id: string; name: string }[]
  value: string[]
  onChange: (ids: string[]) => void
}) {
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-medium text-neutral-700">{legend}</legend>
      {help && <p className="text-sm text-neutral-600">{help}</p>}
      <div className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
        {options.map((o) => (
          <label key={o.id} className="flex gap-1.5">
            <input type="checkbox" checked={value.includes(o.id)}
              onChange={(e) => onChange(e.target.checked ? [...value, o.id] : value.filter((id) => id !== o.id))} /> {o.name}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

/** Pourquoi l'article ne se vend pas en ce moment, et ce qu'il en reste. */
export function Blockers({ item }: { item: Item }) {
  const { t } = useTranslation()
  return (
    <>
      {item.blockers.map((b) => (
        <Badge key={b} tone={b === 'sans_prix' ? 'critical' : b === 'epuise' ? 'warning' : 'neutral'}>{t(`pos.blockers.${b}`)}</Badge>
      ))}
      {!item.sold_out && item.remaining_quantity !== null && <Badge tone="info">{t('pos.remaining', { count: item.remaining_quantity })}</Badge>}
    </>
  )
}

import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'

export function ArchivedToggle({ checked, onChange }: { checked: boolean; onChange: (value: boolean) => void }) {
  const { t } = useTranslation()
  return (
    <label className="flex gap-2">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {t('inventory.showArchived')}
    </label>
  )
}

/** Modifier, puis archiver ou réactiver : un article ou un dépôt ne se supprime jamais. */
export function RowActions({ path, row, onEdit }: { path: string; row: { id: string; name: string; status: string }; onEdit: () => void }) {
  const { t } = useTranslation()
  const active = row.status === 'actif'
  const status = useOrgMutation(() => ({ path: `inventory/${path}/${row.id}/${active ? 'archive' : 'reactivate'}`, here: true }))
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {active && <Button aria-label={t('inventory.editNamed', { name: row.name })} onClick={onEdit}>{t('inventory.edit')}</Button>}
        <Button disabled={status.isPending} aria-label={t(active ? 'inventory.archiveNamed' : 'inventory.reactivateNamed', { name: row.name })}
          onClick={() => status.mutate(undefined)}>{t(active ? 'inventory.archive' : 'inventory.reactivate')}</Button>
      </div>
      <ErrorMessage error={status.error} />
    </div>
  )
}

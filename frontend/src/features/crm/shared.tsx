import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

/** Écran de la relation client ; sans établissement choisi, il le demande. */
export function CrmPage(props: Parameters<typeof AdminPage>[0]) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  if (!establishmentId) return <AdminPage title={props.title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage {...props} />
}

export function Pager({ page, next, onChange }: { page: number; next: string | null; onChange: (page: number) => void }) {
  const { t } = useTranslation()
  if (page === 1 && !next) return null
  return (
    <div className="flex gap-2">
      <Button disabled={page === 1} onClick={() => onChange(page - 1)}>{t('common.previous')}</Button>
      <Button disabled={!next} onClick={() => onChange(page + 1)}>{t('common.next')}</Button>
    </div>
  )
}

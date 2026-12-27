import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

/** Écran du linge ; sans établissement choisi, il le demande. */
export function LinenPage(props: Parameters<typeof AdminPage>[0]) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  if (!establishmentId) return <AdminPage title={props.title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return <AdminPage {...props} />
}

/** Un geste qui demande un motif : annuler un mouvement, refuser une sortie, annuler un inventaire. */
export function ReasonAction({ path, label, confirm, help, named }: { path: string; label: string; confirm: string; help?: string; named?: string }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState<string | null>(null)
  const send = useOrgMutation(() => ({ path, here: true, body: { reason } }), () => setReason(null))
  if (reason === null) return <Button aria-label={named} onClick={() => setReason('')}>{label}</Button>
  return (
    <form className="w-full space-y-3" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <Field label={t('laundry.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      {help && <p className="text-sm text-neutral-600">{help}</p>}
      <ErrorMessage error={send.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="danger" disabled={!reason.trim() || send.isPending}>{confirm}</Button>
        <Button onClick={() => setReason(null)}>{t('common.back')}</Button>
      </div>
    </form>
  )
}

export function Pager({ page, next, onChange }: { page: number; next: string | null; onChange: (page: number) => void }): ReactNode {
  const { t } = useTranslation()
  if (page === 1 && !next) return null
  return (
    <div className="flex gap-2">
      <Button disabled={page === 1} onClick={() => onChange(page - 1)}>{t('common.previous')}</Button>
      <Button disabled={!next} onClick={() => onChange(page + 1)}>{t('common.next')}</Button>
    </div>
  )
}

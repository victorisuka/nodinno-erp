import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, LinkButton } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { useSituation, type Situation } from './model'

/**
 * Cadre commun : la société, sa monnaie et l'état du dossier restent visibles (16.2). Sans dossier,
 * l'écran renvoie vers l'assistant.
 */
export function LedgerFrame({ title, help, loading, error, actions, children }: {
  title: string; help?: string; loading?: boolean; error?: unknown; actions?: ReactNode; children: (situation: Situation) => ReactNode
}) {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const situation = useSituation()
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = situation.data
  return (
    <AdminPage title={title} subtitle={data && <Company situation={data} />} loading={situation.isPending || loading} error={situation.error ?? error}
      actions={data?.ledger && actions}>
      {data && !data.ledger && (
        <section className="space-y-3">
          <p>{t('accounting.noLedger', { name: data.legal_entity })}</p>
          <LinkButton to="/comptabilite">{t('accounting.goToLedger')}</LinkButton>
        </section>
      )}
      {data?.ledger && (
        <>
          {help && <p className="text-sm text-neutral-600">{help}</p>}
          {children(data)}
        </>
      )}
    </AdminPage>
  )
}

export function Company({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  return (
    <span className="flex flex-wrap items-center gap-2">
      <strong className="text-neutral-800">{situation.legal_entity}</strong>
      <span>{t('accounting.booksIn', { currency: situation.currency })}</span>
      {situation.ledger && <Badge tone={situation.ledger.status === 'actif' ? 'good' : 'warning'}>{t(`accounting.ledgerStatus.${situation.ledger.status}`)}</Badge>}
    </span>
  )
}

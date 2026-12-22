import { useId, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ErrorMessage, Page } from '@/components/ui'

export function Select({
  label,
  children,
  ...props
}: ComponentProps<'select'> & { label: string; children: ReactNode }) {
  const id = useId()
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <select id={id} {...props} className="w-full rounded border border-neutral-400 px-3 py-2">
        {children}
      </select>
    </div>
  )
}

/** Les quatre états exigés pour chaque écran : chargement, vide, erreur, accès refusé. */
export function AdminPage({
  title,
  back = '/',
  loading,
  error,
  wide,
  children,
}: {
  title: string
  /** Écran de travail sur toute la largeur (planning). */
  wide?: boolean
  back?: string
  loading?: boolean
  error?: unknown
  children: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <Page title={title} wide={wide}>
      <Link to={back} className="underline">
        {t('common.back')}
      </Link>
      {loading && <p role="status">{t('common.loading')}</p>}
      <ErrorMessage error={error} />
      {!loading && !error && children}
    </Page>
  )
}

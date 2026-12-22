import { useId, type ComponentProps, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ErrorMessage, Loading, Page } from '@/components/ui'

/** Langue des documents remis au client (décision 0036). `inherit` : texte du choix vide. */
export function LanguageSelect({ inherit, value, defaultValue, ...props }: Omit<ComponentProps<'select'>, 'children'> & { label: string; inherit?: string }) {
  const { t } = useTranslation()
  // Les anciennes fiches acceptaient un texte libre : même lecture que le serveur.
  const known = (v: unknown) => (typeof v !== 'string' || !v.trim() ? '' : /^(en|ang)/i.test(v.trim()) ? 'en' : 'fr')
  const chosen = value !== undefined ? { value: known(value) } : { defaultValue: known(defaultValue) }
  return (
    <Select {...props} {...chosen}>
      {inherit && <option value="">{inherit}</option>}
      {['fr', 'en'].map((code) => <option key={code} value={code}>{t(`languages.${code}`)}</option>)}
    </Select>
  )
}

export function Select({
  label,
  children,
  ...props
}: ComponentProps<'select'> & { label: string; children: ReactNode }) {
  const id = useId()
  return (
    <div className="field space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-neutral-700">
        {label}
      </label>
      <select id={id} {...props} className="control">
        {children}
      </select>
    </div>
  )
}

/** Les quatre états exigés pour chaque écran : chargement, vide, erreur, accès refusé. */
export function AdminPage({
  title,
  subtitle,
  actions,
  back,
  loading,
  error,
  wide,
  children,
}: {
  title: string
  subtitle?: ReactNode
  /** Actions principales de l'écran, à droite du titre. */
  actions?: ReactNode
  /** Écran de travail sur toute la largeur (planning). */
  wide?: boolean
  /** Écran parent. Absent pour les écrans du menu, toujours à portée dans la barre latérale. */
  back?: string
  loading?: boolean
  error?: unknown
  children: ReactNode
}) {
  return (
    <Page title={title} subtitle={subtitle} actions={actions} back={back} wide={wide}>
      {loading && <Loading />}
      <ErrorMessage error={error} />
      {!loading && !error && children}
    </Page>
  )
}

import { useContext, useId, type ComponentProps, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ApiError } from '@/api/client'
import { showDates } from '@/lib/dates'
import { cn } from '@/lib/utils'
import { Icon } from './Icon'
import { Logo, LogoMark } from './Logo'
import { InShell } from './shell-context'

export function Page({
  title, subtitle, actions, back, wide = false, brand = false, children,
}: {
  title: string
  subtitle?: ReactNode
  actions?: ReactNode
  back?: string
  wide?: boolean
  /** Panneau de marque à côté du formulaire (écrans d'accès seulement). */
  brand?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation()
  if (!useContext(InShell)) return <AccessPage title={title} brand={brand}>{children}</AccessPage>
  return (
    <main className={cn('mx-auto w-full px-4 py-6 sm:px-6 lg:px-8', wide ? 'max-w-none' : 'max-w-7xl')}>
      <header className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 space-y-1">
          {back && (
            <Link to={back} className="inline-flex items-center gap-1 text-sm text-neutral-600 hover:text-brand-700 print:hidden">
              <Icon name="chevron" className="size-4 rotate-180" />
              {t('common.back')}
            </Link>
          )}
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="text-neutral-600">{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2 print:hidden">{actions}</div>}
      </header>
      <div className="page-body space-y-5">{children}</div>
    </main>
  )
}

/** Écrans d'accès : un formulaire, la marque, rien d'autre. */
function AccessPage({ title, brand, children }: { title: string; brand: boolean; children: ReactNode }) {
  const { t } = useTranslation()
  return (
    <div className={cn('min-h-dvh', brand && 'lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]')}>
      {brand && (
        <aside className="relative hidden overflow-hidden bg-brand-950 p-12 text-white lg:flex lg:flex-col lg:justify-between">
          <LogoMark className="absolute -right-32 -top-10 h-[62%] text-brand-900" />
          <Logo className="relative text-white" />
          <div className="relative max-w-md space-y-3">
            <p className="font-display text-4xl font-semibold leading-tight tracking-tight text-balance">{t('app.promise')}</p>
            <p className="text-lg text-brand-200">{t('app.promiseDetail')}</p>
          </div>
        </aside>
      )}
      <main className="mx-auto flex min-h-dvh w-full max-w-lg flex-col justify-center px-5 py-10">
        <Logo className={cn('mb-8', brand && 'lg:hidden')} />
        <div className="card space-y-5 sm:p-8">
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {children}
        </div>
      </main>
    </div>
  )
}

export function Field({ label, className, ...props }: ComponentProps<'input'> & { label: string }) {
  const id = useId()
  return (
    <div className="field space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-neutral-700">
        {label}
      </label>
      <input id={id} {...props} className={cn('control', className)} />
    </div>
  )
}

export type Variant = 'primary' | 'secondary' | 'danger'
const VARIANTS: Record<Variant, string> = {
  primary: 'border-transparent bg-brand-700 text-white hover:bg-brand-800',
  secondary: 'border-neutral-300 bg-white text-neutral-800 hover:border-neutral-400 hover:bg-neutral-50',
  danger: 'border-transparent bg-red-700 text-white hover:bg-red-800',
}
const BUTTON =
  'inline-flex items-center justify-center gap-2 rounded border px-4 py-2 text-sm font-semibold shadow-card transition-colors disabled:pointer-events-none disabled:opacity-50'

/** Un bouton d'envoi est l'action principale ; les autres restent discrets, sauf mention contraire. */
export function Button({ className, variant, ...props }: ComponentProps<'button'> & { variant?: Variant }) {
  const look = variant ?? (props.type === 'submit' ? 'primary' : 'secondary')
  return <button type="button" {...props} className={cn(BUTTON, VARIANTS[look], className)} />
}

export function LinkButton({ className, variant = 'secondary', ...props }: ComponentProps<typeof Link> & { variant?: Variant }) {
  return <Link {...props} className={cn(BUTTON, VARIANTS[variant], className)} />
}

export type Tone = 'neutral' | 'info' | 'good' | 'warning' | 'critical'
const TONES: Record<Tone, string> = {
  neutral: 'bg-neutral-100 text-neutral-700',
  info: 'bg-brand-100 text-brand-800',
  good: 'bg-emerald-100 text-emerald-800',
  warning: 'bg-amber-100 text-amber-900',
  critical: 'bg-red-100 text-red-800',
}

/** Étiquette d'état : le texte dit l'état, la couleur ne fait que l'appuyer. */
export function Badge({ tone = 'neutral', children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className={cn('inline-block whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-semibold', TONES[tone])}>
      {children}
    </span>
  )
}

/** Titre d'une carte, avec une commande facultative à droite. */
export function CardTitle({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-base font-semibold">{children}</h2>
      {action}
    </div>
  )
}

export function Loading() {
  const { t } = useTranslation()
  return (
    <p role="status" className="flex items-center gap-3 py-6 text-neutral-600">
      <span aria-hidden="true" className="size-4 animate-spin rounded-full border-2 border-brand-200 border-t-brand-600" />
      {t('common.loading')}
    </p>
  )
}

export function ErrorMessage({ error }: { error: unknown }) {
  const { t } = useTranslation()
  if (!error) return null
  let messages = [t('errors.network')]
  if (error instanceof ApiError) {
    messages = Object.values(error.fields).flat().map(String)
    if (messages.length === 0) messages = [error.message || t('errors.unknown')]
  }
  return (
    <div role="alert" className="flex gap-2.5 rounded border border-red-200 bg-red-50 px-3 py-2.5 text-sm text-red-800">
      <Icon name="alert" className="size-5" />
      <div>
        {messages.map((message) => (
          <p key={message}>{showDates(message)}</p>
        ))}
      </div>
    </div>
  )
}

/** Formulaire qui reçoit ses valeurs par nom de champ, sans recharger la page. */
export function Form({
  onSubmit,
  pending,
  error,
  submit,
  children,
}: {
  onSubmit: (values: Record<string, string>) => void
  pending: boolean
  error: unknown
  submit: string
  children: ReactNode
}) {
  function handle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onSubmit(Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>)
  }
  return (
    <form onSubmit={handle} className="form-grid">
      {children}
      <ErrorMessage error={error} />
      <Button type="submit" disabled={pending}>
        {submit}
      </Button>
    </form>
  )
}

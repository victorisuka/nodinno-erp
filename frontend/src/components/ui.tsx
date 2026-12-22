import { useId, type ComponentProps, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { cn } from '@/lib/utils'

export function Page({ title, wide = false, children }: { title: string; wide?: boolean; children: ReactNode }) {
  return (
    <main className={cn('mx-auto space-y-6 p-6', wide ? 'max-w-none' : 'max-w-md')}>
      <h1 className="text-2xl font-semibold">{title}</h1>
      {children}
    </main>
  )
}

export function Field({ label, ...props }: ComponentProps<'input'> & { label: string }) {
  const id = useId()
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <input
        id={id}
        {...props}
        className="w-full rounded border border-neutral-400 px-3 py-2 text-base"
      />
    </div>
  )
}

export function Button({ className, ...props }: ComponentProps<'button'>) {
  return (
    <button
      type="button"
      {...props}
      className={cn('rounded bg-neutral-900 px-4 py-2 text-white disabled:opacity-50', className)}
    />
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
    <div role="alert" className="text-sm text-red-700">
      {messages.map((message) => (
        <p key={message}>{message}</p>
      ))}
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
    <form onSubmit={handle} className="space-y-4">
      {children}
      <ErrorMessage error={error} />
      <Button type="submit" disabled={pending}>
        {submit}
      </Button>
    </form>
  )
}

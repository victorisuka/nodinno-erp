import { cn } from '@/lib/utils'

/** Symbole de Nodinno (N et D imbriqués), redessiné en vectoriel d'après le logo fourni. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="657 472 623 806" aria-hidden="true" fill="currentColor" className={cn('h-8 w-auto', className)}>
      <path d="M657 472h116v116H657zM807 472h358l115 116v575l-115 115H807v-116h309l48-47V636l-47-48H807zM657 622h445l28 28v451l-28 27h-88V738H773v540H657z" />
    </svg>
  )
}

const N = 'v-81h71a28 28 0 0 1 28 28v53h-22v-52a7 7 0 0 0-7-7h-48v59z'
const O = 'h99v53a28 28 0 0 1-28 28h-43a28 28 0 0 1-28-28zm22 22v30a7 7 0 0 0 7 7h41a7 7 0 0 0 7-7v-30z'

/** Le nom, dessiné lui aussi : aucune police à télécharger. */
export function LogoWordmark({ className }: { className?: string }) {
  return (
    <svg viewBox="600 1323 734 115" role="img" aria-label="Nodinno" fill="currentColor" fillRule="evenodd"
      className={cn('h-3.5 w-auto', className)}>
      <path d={`M600 1437${N}M717 1356${O}M915 1356v-33h23v114h-72a28 28 0 0 1-28-28v-53zm-55 22v30a7 7 0 0 0 7 7h48v-37zM955 1356h22v81h-22zM995 1437${N}M1116 1437${N}M1234 1356${O}`} />
    </svg>
  )
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-2.5 text-brand-500', className)}>
      <LogoMark />
      <LogoWordmark />
    </span>
  )
}

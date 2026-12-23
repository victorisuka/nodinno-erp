import { useEffect, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'

/** Panneau posé sur l'écran de vente : en bas sur téléphone, au centre sur tablette. */
export function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const { t } = useTranslation()
  const box = useRef<HTMLDivElement>(null)
  const close = useRef(onClose)
  useEffect(() => { close.current = onClose })
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    box.current?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close.current()
      if (event.key !== 'Tab' || !box.current) return
      // Le clavier reste dans le panneau tant qu'il est ouvert.
      const stops = [...box.current.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select, textarea, a[href]')]
      const [first, last] = [stops[0], stops[stops.length - 1]]
      if (event.shiftKey && (document.activeElement === first || document.activeElement === box.current)) { event.preventDefault(); last?.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('keydown', onKey); before?.focus() }
  }, [])
  // Hors du panneau appelant : un parent collé à l'écran la ferait passer sous le menu.
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end justify-center sm:items-center sm:p-6">
      <div aria-hidden="true" className="absolute inset-0 bg-neutral-900/50" onClick={onClose} />
      <div ref={box} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}
        className="relative max-h-[90dvh] w-full max-w-xl space-y-4 overflow-y-auto rounded-t-2xl bg-white p-5 shadow-card outline-none sm:rounded-2xl">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">{title}</h2>
          <Button className="min-h-11" onClick={onClose}>{t('pos.close')}</Button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}

import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'

const WIDTH = 600
const HEIGHT = 200

/** Signature au doigt, au stylet ou à la souris ; `onChange` reçoit l'image, ou rien si elle est effacée. */
export function SignaturePad({ onChange }: { onChange: (image: Blob | null) => void }) {
  const { t } = useTranslation()
  const canvas = useRef<HTMLCanvasElement>(null)
  const drawing = useRef(false)

  function brush() {
    const context = canvas.current?.getContext('2d')
    if (context) {
      context.lineWidth = 2.5
      context.lineCap = 'round'
      context.lineJoin = 'round'
    }
    return context
  }
  /** Position dans l'image, quelle que soit la largeur affichée. */
  function point(e: React.PointerEvent<HTMLCanvasElement>) {
    const box = e.currentTarget.getBoundingClientRect()
    return [((e.clientX - box.left) * WIDTH) / box.width, ((e.clientY - box.top) * HEIGHT) / box.height] as const
  }
  function stop() {
    if (!drawing.current) return
    drawing.current = false
    canvas.current?.toBlob(onChange, 'image/png')
  }
  return (
    <div className="space-y-2">
      <canvas ref={canvas} width={WIDTH} height={HEIGHT} aria-label={t('banquets.quote.signHere')} role="img"
        className="w-full max-w-xl touch-none select-none rounded border border-neutral-400 bg-white"
        // Sans cela, la souris sélectionne la page et interrompt le tracé.
        onMouseDown={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          drawing.current = true
          e.currentTarget.setPointerCapture?.(e.pointerId)
          const context = brush()
          const [x, y] = point(e)
          context?.beginPath()
          context?.moveTo(x, y)
          context?.lineTo(x + 0.1, y)
          context?.stroke()
        }}
        onPointerMove={(e) => {
          if (!drawing.current) return
          const context = brush()
          context?.lineTo(...point(e))
          context?.stroke()
        }}
        onPointerUp={stop} onPointerCancel={stop} />
      <Button onClick={() => { brush()?.clearRect(0, 0, WIDTH, HEIGHT); onChange(null) }}>{t('banquets.quote.clearSignature')}</Button>
    </div>
  )
}

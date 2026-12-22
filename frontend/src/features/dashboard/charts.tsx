import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { shortDay } from './format'

export type Point = { day: string; value: number }

const HEIGHT = 232
const PAD = { top: 16, right: 16, bottom: 28, left: 52 }

/** Graduations rondes de zéro au premier palier qui contient le maximum. */
function ticks(max: number) {
  if (max <= 0) return [0, 1]
  const rough = max / 4
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough) ?? 10 * power
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => i * step)
}

/** Courbe d'une seule mesure par journée clôturée : repère au survol et au clavier, chiffres en tableau. */
export function TrendChart({ points, label, format, max }: {
  points: Point[]
  label: string
  format: (value: number, compact?: boolean) => string
  /** Plafond naturel de la mesure (100 % pour l'occupation). */
  max?: number
}) {
  const { t } = useTranslation()
  const box = useRef<HTMLDivElement>(null)
  const id = useId()
  const [width, setWidth] = useState(640)
  const [at, setAt] = useState<number | null>(null)
  useEffect(() => {
    if (!box.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(entry.contentRect.width, 240)))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])

  const marks = max ? [0, max / 4, max / 2, (max * 3) / 4, max] : ticks(Math.max(...points.map((p) => p.value)))
  const top = marks[marks.length - 1]
  const inner = width - PAD.left - PAD.right
  const x = (i: number) => PAD.left + (points.length === 1 ? inner / 2 : (i * inner) / (points.length - 1))
  const y = (value: number) => HEIGHT - PAD.bottom - (value / top) * (HEIGHT - PAD.top - PAD.bottom)
  const line = points.map((p, i) => `${i ? 'L' : 'M'}${x(i)} ${y(p.value)}`).join('')
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(inner / 72))))
  const last = points.length - 1
  const shown = at !== null && at <= last ? at : null

  function near(clientX: number) {
    const left = box.current?.getBoundingClientRect().left ?? 0
    const ratio = (clientX - left - PAD.left) / inner
    setAt(Math.min(last, Math.max(0, Math.round(ratio * last))))
  }
  function onKey(event: KeyboardEvent) {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key]
    if (!move) return
    event.preventDefault()
    setAt((i) => Math.min(last, Math.max(0, (i ?? last) + move)))
  }

  return (
    <>
      <div ref={box} className="relative" onPointerMove={(e) => near(e.clientX)} onPointerLeave={() => setAt(null)}>
        <svg width={width} height={HEIGHT} className="block max-w-full" role="img" tabIndex={0} aria-labelledby={id}
          onKeyDown={onKey} onFocus={() => setAt(last)} onBlur={() => setAt(null)}>
          <title id={id}>{t('dashboard.chartTitle', { label, from: shortDay(points[0].day), to: shortDay(points[last].day) })}</title>
          {marks.map((mark) => (
            <g key={mark}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(mark)} y2={y(mark)} className="stroke-neutral-200" />
              <text x={PAD.left - 10} y={y(mark) + 4} textAnchor="end" className="fill-neutral-500 text-xs tabular-nums">{format(mark, true)}</text>
            </g>
          ))}
          {points.map((p, i) => (last - i) % every === 0 && (
            <text key={p.day} x={x(i)} y={HEIGHT - 8} textAnchor={i === last && points.length > 1 ? 'end' : 'middle'} className="fill-neutral-500 text-xs">{shortDay(p.day)}</text>
          ))}
          {points.length > 1 && (
            <>
              <path d={`${line}L${x(last)} ${y(0)}L${x(0)} ${y(0)}Z`} className="fill-brand-500/10" />
              <path d={line} fill="none" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" className="stroke-brand-600" />
            </>
          )}
          {shown !== null && <line x1={x(shown)} x2={x(shown)} y1={PAD.top} y2={y(0)} className="stroke-neutral-400" />}
          <circle cx={x(shown ?? last)} cy={y(points[shown ?? last].value)} r="5" strokeWidth="2" className="fill-brand-600 stroke-white" />
        </svg>
        {shown !== null && (
          <div role="status" className="pointer-events-none absolute top-1 whitespace-nowrap rounded-lg border border-neutral-200 bg-white px-3 py-2 text-sm shadow-pop"
            style={shown > last / 2 ? { right: width - x(shown) + 12 } : { left: x(shown) + 12 }}>
            <p className="font-semibold text-neutral-900">{format(points[shown].value)}</p>
            <p className="text-xs text-neutral-600">{shortDay(points[shown].day)}</p>
          </div>
        )}
      </div>
      <details className="mt-2 text-sm">
        <summary>{t('dashboard.seeFigures')}</summary>
        <table className="mt-2 w-full max-w-sm">
          <thead><tr><th>{t('reports.day')}</th><th className="text-right">{label}</th></tr></thead>
          <tbody>
            {[...points].reverse().map((p) => (
              <tr key={p.day} className="border-t border-neutral-200"><td>{shortDay(p.day)}</td><td className="text-right">{format(p.value)}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  )
}

export type Slice = { key: string; label: string; value: number; color: string }

/** Répartition d'un tout en quelques états. Chaque part est nommée et chiffrée dans la légende. */
export function Donut({ slices, total, caption }: { slices: Slice[]; total: number; caption: string }) {
  const [over, setOver] = useState<string | null>(null)
  const R = 42
  const around = 2 * Math.PI * R
  const drawn = slices.filter((s) => s.value > 0)
  const gap = drawn.length > 1 ? 2 : 0
  const focus = slices.find((s) => s.key === over)
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-4">
      <div className="relative size-40 shrink-0">
        <svg viewBox="0 0 108 108" aria-hidden="true" className="-rotate-90">
          {drawn.map((s, i) => {
            const before = drawn.slice(0, i).reduce((sum, d) => sum + d.value, 0)
            return (
              <circle key={s.key} cx="54" cy="54" r={R} fill="none" stroke={s.color} strokeWidth={over === s.key ? 17 : 14}
                strokeDasharray={`${Math.max((s.value / total) * around - gap, 1)} ${around}`} strokeDashoffset={-(before / total) * around}
                onPointerEnter={() => setOver(s.key)} onPointerLeave={() => setOver(null)} />
            )
          })}
        </svg>
        <p className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
          <span className="text-3xl font-semibold leading-none text-neutral-900">{focus ? focus.value : total}</span>
          <span className="mt-1 max-w-20 text-xs text-neutral-600">{focus ? focus.label : caption}</span>
        </p>
      </div>
      <ul className="min-w-44 flex-1 space-y-1 text-sm">
        {slices.map((s) => (
          <li key={s.key} onPointerEnter={() => setOver(s.key)} onPointerLeave={() => setOver(null)}
            className={`flex items-center gap-2.5 rounded px-2 py-1.5 ${over === s.key ? 'bg-neutral-100' : ''}`}>
            <span aria-hidden="true" className="size-2.5 rounded-sm" style={{ background: s.color }} />
            <span className="flex-1 text-neutral-700">{s.label}</span>
            <span className="font-semibold tabular-nums text-neutral-900">{s.value}</span>
            <span className="w-11 text-right tabular-nums text-neutral-500">{Math.round((s.value / total) * 100)} %</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

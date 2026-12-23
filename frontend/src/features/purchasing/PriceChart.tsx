import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { showDates } from '@/lib/dates'
import type { PriceHistory } from './model'

const HEIGHT = 260
const PAD = { top: 16, right: 16, bottom: 28, left: 64 }
/** Trois teintes qui restent distinctes pour un daltonien ; au-delà, un gris commun. */
const COLORS = ['#257de0', '#f47230', '#00b894']
const OTHER = '#8b9ca8'
const at = (day: string) => Date.parse(`${day}T00:00:00Z`)

/** Graduations rondes autour des valeurs ; une courbe de prix ne part pas forcément de zéro. */
function scale(values: number[]) {
  const low = Math.min(...values)
  const high = Math.max(...values)
  const rough = (high - low || high || 1) / 4
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough) ?? 10 * power
  const first = Math.max(0, Math.floor(low / step) - (low === high ? 1 : 0))
  const last = Math.ceil(high / step) + (low === high ? 1 : 0)
  return Array.from({ length: Math.max(last - first, 1) + 1 }, (_, i) => (first + i) * step)
}

/** Prix d'une unité de stock dans le temps, une ligne par fournisseur ; les chiffres sont en tableau dessous. */
export function PriceChart({ prices, suppliers, format }: Pick<PriceHistory, 'prices' | 'suppliers'> & { format: (value: number) => string }) {
  const { t } = useTranslation()
  const box = useRef<HTMLDivElement>(null)
  const id = useId()
  const [width, setWidth] = useState(640)
  const [shown, setShown] = useState<number | null>(null)
  useEffect(() => {
    if (!box.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(entry.contentRect.width, 240)))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])

  // Les vendeurs les plus fréquents gardent une couleur ; l'ordre ne dépend pas du prix.
  const main = [...suppliers].sort((a, b) => b.purchases - a.purchases || a.supplier.localeCompare(b.supplier)).slice(0, COLORS.length)
  const color = (supplier: string) => COLORS[main.findIndex((s) => s.supplier_id === supplier)] ?? OTHER
  const marks = scale(prices.map((p) => Number(p.main_price)))
  const [bottom, top] = [marks[0], marks[marks.length - 1]]
  const [start, end] = [at(prices[0].day), at(prices[prices.length - 1].day)]
  const inner = width - PAD.left - PAD.right
  const x = (day: string) => PAD.left + (start === end ? inner / 2 : ((at(day) - start) / (end - start)) * inner)
  const y = (value: number) => HEIGHT - PAD.bottom - ((value - bottom) / (top - bottom)) * (HEIGHT - PAD.top - PAD.bottom)
  const points = prices.map((p) => ({ ...p, x: x(p.day), y: y(Number(p.main_price)) }))
  const active = shown === null ? null : points[shown]

  function near(event: React.PointerEvent) {
    const area = box.current?.getBoundingClientRect()
    if (!area) return
    const far = points.map((p) => Math.hypot(p.x - (event.clientX - area.left), p.y - (event.clientY - area.top)))
    setShown(far.indexOf(Math.min(...far)))
  }
  function onKey(event: KeyboardEvent) {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key]
    if (!move) return
    event.preventDefault()
    setShown((i) => Math.min(points.length - 1, Math.max(0, (i ?? points.length - 1) + move)))
  }
  const digits = marks.some((m) => m % 1) ? 2 : 0
  return (
    <>
      <div ref={box} className="relative" onPointerMove={near} onPointerLeave={() => setShown(null)}>
        <svg width={width} height={HEIGHT} className="block max-w-full" role="img" tabIndex={0} aria-labelledby={id}
          onKeyDown={onKey} onFocus={() => setShown(points.length - 1)} onBlur={() => setShown(null)}>
          <title id={id}>{t('purchasing.history.chartTitle', { from: showDates(prices[0].day), to: showDates(prices[prices.length - 1].day) })}</title>
          {marks.map((mark) => (
            <g key={mark}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(mark)} y2={y(mark)} className="stroke-neutral-200" />
              <text x={PAD.left - 10} y={y(mark) + 4} textAnchor="end" className="fill-neutral-500 text-xs tabular-nums">
                {mark.toLocaleString('fr-FR', { minimumFractionDigits: digits, maximumFractionDigits: 6 })}
              </text>
            </g>
          ))}
          <text x={start === end ? x(prices[0].day) : PAD.left} y={HEIGHT - 8} textAnchor={start === end ? 'middle' : 'start'} className="fill-neutral-500 text-xs">{showDates(prices[0].day)}</text>
          {start !== end && <text x={width - PAD.right} y={HEIGHT - 8} textAnchor="end" className="fill-neutral-500 text-xs">{showDates(prices[prices.length - 1].day)}</text>}
          {main.map((s) => (
            <polyline key={s.supplier_id} fill="none" stroke={color(s.supplier_id)} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round"
              points={points.filter((p) => p.supplier_id === s.supplier_id).map((p) => `${p.x},${p.y}`).join(' ')} />
          ))}
          {points.map((p, i) => <circle key={p.id} cx={p.x} cy={p.y} r={i === shown ? 6 : 4.5} strokeWidth="2" fill={color(p.supplier_id)} className="stroke-white" />)}
        </svg>
        {active && (
          <div role="status" className="pointer-events-none absolute top-1 whitespace-nowrap rounded-lg border border-neutral-200 bg-white px-3 py-2 text-sm shadow-pop"
            style={active.x > width / 2 ? { right: width - active.x + 12 } : { left: active.x + 12 }}>
            <p className="font-semibold text-neutral-900">{format(Number(active.main_price))}</p>
            <p className="text-xs text-neutral-600">{active.supplier} · {showDates(active.day)}</p>
          </div>
        )}
      </div>
      {suppliers.length > 1 && (
        <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {main.map((s) => <Key key={s.supplier_id} color={color(s.supplier_id)} name={s.supplier} />)}
          {suppliers.length > main.length && <Key color={OTHER} name={t('purchasing.history.others')} />}
        </ul>
      )}
    </>
  )
}

const Key = ({ color, name }: { color: string; name: string }) => (
  <li className="flex items-center gap-2"><span aria-hidden="true" className="size-2.5 rounded-full" style={{ background: color }} />{name}</li>
)

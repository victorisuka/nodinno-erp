import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type Cell = ReactNode

/** Un tableau d'un rapport : titre, colonnes, chiffres à droite. */
export function ReportBlock({ title, heads, rows, empty, figures = 0, strong = [], note, action }: {
  title: string
  heads: string[]
  rows: Cell[][]
  /** Sans texte, un bloc vide ne s'affiche pas. */
  empty?: string
  /** Les dernières colonnes, alignées à droite. */
  figures?: number
  strong?: number[]
  note?: string
  action?: ReactNode
}) {
  if (rows.length === 0 && !empty) return null
  const right = (i: number) => i >= heads.length - figures && 'text-right tabular-nums'
  return (
    <section className="card min-w-0" aria-label={title}>
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {note && rows.length > 0 && <p className="mb-3 text-sm text-neutral-600">{note}</p>}
      {rows.length === 0 ? <p>{empty}</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            {heads.some(Boolean) && <thead><tr className="text-left text-neutral-600">{heads.map((h, i) => <th key={i} className={cn('px-2 py-1.5 font-medium first:pl-0 last:pr-0', right(i))}>{h}</th>)}</tr></thead>}
            <tbody>
              {rows.map((row, r) => (
                <tr key={r} className={cn('border-t border-neutral-200', strong.includes(r) && 'font-semibold')}>
                  {row.map((cell, i) => <td key={i} className={cn('px-2 py-1.5 align-top first:pl-0 last:pr-0', right(i))}>{cell}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {action && <div className="mt-3 print:hidden">{action}</div>}
    </section>
  )
}

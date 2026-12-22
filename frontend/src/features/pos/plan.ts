import type { components } from '@/api/schema'

export type PlanTable = Required<components['schemas']['PlanTable']>
export type Shape = PlanTable['shape']
/** Table du plan ; `key` sert à l'écran tant que le serveur ne l'a pas numérotée. */
export type Placed = { key: string; id?: string; number: string; seats: number; shape: Shape; x: number; y: number }

/** Cases occupées (largeur, hauteur), comme dans `services/floor.py`. */
export const SIZES: Record<Shape, [number, number]> = { carree: [2, 2], ronde: [2, 2], longue: [4, 2] }
export const CELL = 52

export const place = (table: { x: number; y: number; shape?: Shape }) => {
  const [width, height] = SIZES[table.shape ?? 'carree']
  return { gridColumn: `${table.x + 1} / span ${width}`, gridRow: `${table.y + 1} / span ${height}` }
}

/** Le plan s'arrête à la dernière table : la tablette n'affiche pas de vide. */
export function extent(tables: { x: number; y: number; shape?: Shape }[]) {
  const ends = tables.map((t) => [t.x + SIZES[t.shape ?? 'carree'][0], t.y + SIZES[t.shape ?? 'carree'][1]])
  return { columns: Math.max(6, ...ends.map(([x]) => x)), rows: Math.max(2, ...ends.map(([, y]) => y)) }
}

/** La table tient dans la grille et n'en recouvre aucune autre. */
export function fits(tables: Placed[], table: Placed, columns: number, rows: number) {
  const [width, height] = SIZES[table.shape]
  if (table.x < 0 || table.y < 0 || table.x + width > columns || table.y + height > rows) return false
  return tables.every((other) => {
    if (other.key === table.key) return true
    const [w, h] = SIZES[other.shape]
    return table.x + width <= other.x || other.x + w <= table.x || table.y + height <= other.y || other.y + h <= table.y
  })
}

/** Première place libre, une case d'écart avec la voisine, sur une largeur d'écran courante. */
export function firstFree(tables: Placed[], table: Placed, columns: number, rows: number): Placed | null {
  const width = Math.min(columns, 15)
  for (let y = 0; y < rows; y += 3) {
    for (let x = 0; x < width; x += 3) {
      const candidate = { ...table, x, y }
      if (fits(tables, candidate, columns, rows)) return candidate
    }
  }
  return null
}

/** Numéro suivant le plus grand déjà donné, toutes zones confondues. */
export const nextNumber = (tables: { number: string }[]) =>
  String(Math.max(0, ...tables.map((t) => Number(t.number)).filter(Number.isFinite)) + 1)

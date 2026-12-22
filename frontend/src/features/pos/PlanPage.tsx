import { useState, type KeyboardEvent, type PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { cn } from '@/lib/utils'
import { CELL, firstFree, fits, nextNumber, place, SIZES, type Placed, type Shape } from './plan'

type Plan = components['schemas']['FloorPlan']
type Draft = { key: string; id?: string; name: string; tables: Placed[] }

/** E104 Plan de salle : un responsable place les tables, zone par zone (4.1). */
export function PlanPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const plan = useHereQuery<Plan>(`pos/outlets/${id}/floor-plan`)
  return (
    <AdminPage wide back="/points-de-vente" loading={plan.isPending} error={plan.error}
      title={plan.data ? t('pos.plan.title', { name: plan.data.outlet_name }) : t('pos.plan.draw')} subtitle={t('pos.plan.help')}>
      {plan.data && <Editor key={plan.data.version} plan={plan.data} />}
    </AdminPage>
  )
}

const key = () => crypto.randomUUID()
const STEPS: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }

function Editor({ plan }: { plan: Plan }) {
  const { t } = useTranslation()
  const [areas, setAreas] = useState<Draft[]>(() => plan.areas.map((a) => ({
    key: a.id, id: a.id, name: a.name,
    tables: a.tables.map((row) => ({ key: row.id, id: row.id, number: row.number, seats: row.seats ?? 4, shape: row.shape ?? 'carree', x: row.x ?? 0, y: row.y ?? 0 })),
  })))
  const [areaKey, setAreaKey] = useState(areas[0]?.key)
  const [tableKey, setTableKey] = useState<string | null>(null)
  const [changed, setChanged] = useState(false)
  const [full, setFull] = useState(false)
  const [drag, setDrag] = useState<{ key: string; dx: number; dy: number } | null>(null)
  const save = useOrgMutation<Plan>(() => ({
    path: `pos/outlets/${plan.outlet_id}/floor-plan`, method: 'PUT', here: true,
    body: { version: plan.version, areas: areas.map((a) => ({ id: a.id, name: a.name, tables: a.tables.map(({ id, number, seats, shape, x, y }) => ({ id, number, seats, shape, x, y })) })) },
  }))
  const area = areas.find((a) => a.key === areaKey) ?? areas[0]
  const table = area?.tables.find((row) => row.key === tableKey)

  const edit = (next: Draft[]) => { setAreas(next); setChanged(true); setFull(false) }
  const editArea = (values: Partial<Draft>) => edit(areas.map((a) => (a.key === area.key ? { ...a, ...values } : a)))
  /** Un déplacement ou une forme qui recouvrirait une autre table est ignoré. */
  const editTable = (next: Placed) => {
    if (fits(area.tables, next, plan.columns, plan.rows)) editArea({ tables: area.tables.map((row) => (row.key === next.key ? next : row)) })
  }
  const addArea = () => {
    const fresh = { key: key(), name: t('pos.plan.areaNumber', { number: areas.length + 1 }), tables: [] }
    edit([...areas, fresh])
    setAreaKey(fresh.key)
  }
  const addTable = () => {
    const blank: Placed = { key: key(), number: nextNumber(areas.flatMap((a) => a.tables)), seats: table?.seats ?? 4, shape: table?.shape ?? 'carree', x: 0, y: 0 }
    const placed = firstFree(area.tables, blank, plan.columns, plan.rows)
    if (!placed) return setFull(true)
    editArea({ tables: [...area.tables, placed] })
    setTableKey(placed.key)
  }
  const onKeys = (event: KeyboardEvent, row: Placed) => {
    const step = STEPS[event.key]
    if (!step) return
    event.preventDefault()
    editTable({ ...row, x: row.x + step[0], y: row.y + step[1] })
  }
  /** Pointeur (souris ou doigt) : la table suit, puis se pose sur la case la plus proche. */
  const onDown = (event: PointerEvent<HTMLButtonElement>, row: Placed) => {
    const [startX, startY] = [event.clientX, event.clientY]
    const button = event.currentTarget
    button.setPointerCapture(event.pointerId)
    setTableKey(row.key)
    const move = (e: globalThis.PointerEvent) => setDrag({ key: row.key, dx: e.clientX - startX, dy: e.clientY - startY })
    const stop = (e: globalThis.PointerEvent) => {
      button.removeEventListener('pointermove', move)
      button.removeEventListener('pointerup', stop)
      button.removeEventListener('pointercancel', stop)
      setDrag(null)
      const [x, y] = [Math.round((e.clientX - startX) / CELL), Math.round((e.clientY - startY) / CELL)]
      if (e.type === 'pointerup' && (x || y)) editTable({ ...row, x: row.x + x, y: row.y + y })
    }
    button.addEventListener('pointermove', move)
    button.addEventListener('pointerup', stop)
    button.addEventListener('pointercancel', stop)
  }

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {areas.length > 0 && (
            <div role="tablist" aria-label={t('pos.plan.areas')} className="tabs">
              {areas.map((a) => <button key={a.key} type="button" role="tab" aria-selected={a.key === area.key} className="tab" onClick={() => { setAreaKey(a.key); setTableKey(null) }}>{a.name}</button>)}
            </div>
          )}
          <Button onClick={addArea}>{t('pos.plan.addArea')}</Button>
        </div>
        <div className="flex items-center gap-3">
          {changed && <span role="status" className="text-sm text-neutral-600">{t('pos.plan.unsaved')}</span>}
          <Button variant="primary" disabled={!changed || save.isPending} onClick={() => save.mutate(undefined)}>{t('profile.save')}</Button>
        </div>
      </div>
      <ErrorMessage error={save.error} />
      {!area && <p>{t('pos.plan.noArea')}</p>}
      {area && (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
          <section className="card overflow-auto" aria-label={area.name}>
            <div className="relative grid" style={{
              width: plan.columns * CELL, gridTemplateColumns: `repeat(${plan.columns}, ${CELL}px)`, gridTemplateRows: `repeat(12, ${CELL}px)`, gridAutoRows: CELL,
              backgroundImage: 'radial-gradient(var(--color-neutral-300) 1.5px, transparent 1.5px)', backgroundSize: `${CELL}px ${CELL}px`, backgroundPosition: `-${CELL / 2}px -${CELL / 2}px`,
            }}>
              {area.tables.map((row) => (
                <div key={row.key} style={{ ...place(row), ...(drag?.key === row.key ? { transform: `translate(${drag.dx}px, ${drag.dy}px)`, zIndex: 1 } : {}) }} className="p-1">
                  <button type="button" aria-pressed={row.key === tableKey} aria-label={t('pos.floor.table', { number: row.number })}
                    onClick={() => setTableKey(row.key)} onKeyDown={(e) => onKeys(e, row)} onPointerDown={(e) => onDown(e, row)}
                    className={cn('flex size-full cursor-grab touch-none flex-col items-center justify-center border-2 bg-white', row.shape === 'ronde' ? 'rounded-full' : 'rounded-lg',
                      row.key === tableKey ? 'border-brand-700 ring-3 ring-brand-500/20' : 'border-neutral-400')}>
                    <strong>{row.number}</strong><span className="text-xs">{t('pos.floor.seats', { count: row.seats })}</span>
                  </button>
                </div>
              ))}
            </div>
          </section>
          <div className="card space-y-5">
            <div className="space-y-3">
              <CardTitle action={<Button onClick={addTable}>{t('pos.plan.addTable')}</Button>}>{t('pos.plan.area')}</CardTitle>
              {full && <p role="alert">{t('pos.plan.full')}</p>}
              <Field label={t('pos.plan.areaName')} value={area.name} maxLength={60} required onChange={(e) => editArea({ name: e.target.value })} />
              <Button onClick={() => {
                if (area.tables.length && !window.confirm(t('pos.plan.confirmArea', { name: area.name }))) return
                edit(areas.filter((a) => a.key !== area.key))
              }}>{t('pos.plan.removeArea')}</Button>
            </div>
            {table ? (
              <div className="space-y-3 border-t border-neutral-200 pt-4">
                <CardTitle>{t('pos.floor.table', { number: table.number })}</CardTitle>
                <Field label={t('pos.plan.number')} value={table.number} maxLength={10} required onChange={(e) => editTable({ ...table, number: e.target.value })} />
                <Field label={t('pos.plan.seats')} type="number" min="1" max="99" required value={table.seats || ''} onChange={(e) => editTable({ ...table, seats: Number(e.target.value) })} />
                <Select label={t('pos.plan.shape')} value={table.shape} onChange={(e) => editTable({ ...table, shape: e.target.value as Shape })}>
                  {Object.keys(SIZES).map((shape) => <option key={shape} value={shape}>{t(`pos.plan.shapes.${shape}`)}</option>)}
                </Select>
                <Button onClick={() => editArea({ tables: area.tables.filter((row) => row.key !== table.key) })}>{t('pos.plan.removeTable')}</Button>
              </div>
            ) : <p className="text-sm text-neutral-600">{t('pos.plan.selectTable')}</p>}
          </div>
        </div>
      )}
    </>
  )
}

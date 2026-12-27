import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { only, pieces, useSupply, type LinenBoard } from './model'

/** Le linge qui manque, demandé aux Achats ; déduit de ce qui est déjà demandé. */
export function PurchaseForm({ board, onDone, onCancel }: { board: LinenBoard; onDone: (number: string) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const supply = useSupply()
  // La même demande, renvoyée après une coupure, ne part qu'une fois.
  const [operation] = useState(() => crypto.randomUUID())
  const [chosen, setDepartment] = useState<string | null>(null)
  const [needed, setNeeded] = useState('')
  const rows = board.types.filter((row) => row.missing)
  const [typed, setTyped] = useState<Record<string, string>>(() => Object.fromEntries(rows.map((row) => [row.id, String(Math.max(row.missing! - row.asked.reduce((n, a) => n + a.quantity, 0), 0))])))
  const departments = supply.data?.departments ?? []
  const department = chosen ?? only(departments)
  const lines = rows.flatMap((row) => { const quantity = pieces(typed[row.id]); return quantity ? [{ linen_type_id: row.id, quantity }] : [] })
  const send = useOrgMutation<{ number: string }>(() => ({
    path: 'laundry/purchases', here: true, body: { operation_id: operation, department_id: department, needed_on: needed, lines },
  }), (data) => onDone(data.number))
  return (
    <form aria-label={t('laundry.purchase.ask')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <CardTitle action={<Button onClick={onCancel}>{t('common.cancel')}</Button>}>{t('laundry.purchase.ask')}</CardTitle>
      <ErrorMessage error={supply.error} />
      {supply.data && departments.length === 0 ? <p>{t('laundry.purchase.inactive')}</p> : (
        <>
          <p className="text-sm text-neutral-600">{t('laundry.purchase.help')}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Select label={t('laundry.purchase.department')} required value={department} onChange={(e) => setDepartment(e.target.value)}>
              <option value="">{t('laundry.choose')}</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
            <Field type="date" label={t('laundry.purchase.needed')} required value={needed} onChange={(e) => setNeeded(e.target.value)} />
          </div>
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id} className="flex flex-wrap items-end gap-3 py-2">
                <div className="min-w-40 flex-1 self-center"><p className="font-semibold">{row.name}</p><p className="text-sm text-neutral-600">{t('laundry.missing', { count: row.missing! })}</p></div>
                <Field label={t('laundry.quantity')} aria-label={t('laundry.quantityOf', { name: row.name })} className="w-28" inputMode="numeric" pattern="[0-9]*" value={typed[row.id]} onChange={(e) => setTyped({ ...typed, [row.id]: e.target.value })} />
              </li>
            ))}
          </ul>
          <ErrorMessage error={send.error} />
          <Button type="submit" variant="primary" className="min-h-11" disabled={!lines.length || !department || !needed || send.isPending}>{t('laundry.purchase.send')}</Button>
        </>
      )}
    </form>
  )
}

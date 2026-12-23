import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { useSetup, type Category, type Term } from './model'

type Row = Category & Partial<Term>

/** Listes de l'organisation : catégories de fournisseurs et conditions de paiement (Achats, 3.1). */
export function PurchasingConfigPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const setup = useSetup()
  const title = t('menu.purchasing.config')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={t('purchasing.configHelp')} loading={setup.isPending} error={setup.error}>
      <List title={t('purchasing.categories')} path="categories" rows={setup.data?.categories ?? []} />
      <List title={t('purchasing.terms')} path="payment-terms" rows={setup.data?.terms ?? []} dated />
    </AdminPage>
  )
}

function List({ title, path, rows, dated = false }: { title: string; path: string; rows: Row[]; dated?: boolean }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState<string | null>(null)
  const [added, setAdded] = useState(0)
  const save = useOrgMutation<Row, { row?: Row; body: Record<string, unknown> }>(({ row, body }) => ({
    path: `purchasing/${path}${row ? `/${row.id}` : ''}`, method: row ? 'PATCH' : 'POST', here: true, body: row ? { version: row.version, ...body } : body,
  }), () => { setEditing(null); setAdded(added + 1) })
  const read = (v: Record<string, string>) => ({ name: v.name, ...(dated ? { days: Number(v.days), end_of_month: v.end_of_month === 'on' } : {}) })
  const fields = (row?: Row) => (
    <>
      <Field name="name" label={t('purchasing.label')} defaultValue={row?.name} maxLength={60} required />
      {dated && <Field name="days" type="number" min={0} max={365} label={t('purchasing.days')} defaultValue={row?.days ?? 0} required />}
      {dated && <label className="flex gap-2 text-sm"><input type="checkbox" name="end_of_month" defaultChecked={row?.end_of_month} /> {t('purchasing.endOfMonth')}</label>}
    </>
  )
  return (
    <section className="space-y-4">
      <CardTitle>{title}</CardTitle>
      <ul className="divide-y">
        {rows.map((row) => (
          <li key={row.id} className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex flex-wrap items-center gap-2">
                <strong>{row.name}</strong>
                {dated && <span className="text-sm text-neutral-600">{t('purchasing.termDetail', { count: row.days })} {row.end_of_month && t('purchasing.thenEndOfMonth')}</span>}
                {row.status === 'archive' && <Badge>{t('purchasing.archived')}</Badge>}
              </p>
              <div className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('purchasing.editNamed', { name: row.name })} onClick={() => setEditing(editing === row.id ? null : row.id)}>{t('purchasing.edit')}</Button>}
                <Button disabled={save.isPending} aria-label={t(row.status === 'actif' ? 'purchasing.archiveNamed' : 'purchasing.reactivateNamed', { name: row.name })}
                  onClick={() => save.mutate({ row, body: { status: row.status === 'actif' ? 'archive' : 'actif' } })}>
                  {t(row.status === 'actif' ? 'purchasing.archive' : 'purchasing.reactivate')}
                </Button>
              </div>
            </div>
            {editing === row.id && <Form pending={save.isPending} error={null} submit={t('purchasing.save')} onSubmit={(v) => save.mutate({ row, body: read(v) })}>{fields(row)}</Form>}
          </li>
        ))}
      </ul>
      <ErrorMessage error={save.error} />
      <Form key={added} pending={save.isPending} error={null} submit={t('purchasing.add')} onSubmit={(v) => save.mutate({ body: read(v) })}>{fields()}</Form>
    </section>
  )
}

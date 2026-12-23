import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

type Mine = components['schemas']['MyPin']
type Row = components['schemas']['PinRow']
const day = (value: string) => new Date(value).toLocaleDateString('fr-FR')

/** Son propre code PIN ; un responsable voit aussi qui en a un, et le retire au besoin (8.5). */
export function PinsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const manages = canHere('pos_config.manage')
  const mine = useHereQuery<Mine>('pos/pins/mine')
  const list = useHereQuery<Row[]>('pos/pins', manages)
  const [version, setVersion] = useState(0)
  const save = useOrgMutation<Mine, Record<string, string>>(
    (v) => ({ path: 'pos/pins/mine', method: 'PUT', here: true, body: { password: v.password, pin: v.pin } }),
    () => setVersion(version + 1),
  )
  const remove = useOrgMutation<null, Row>((row) => ({ path: `pos/pins/${row.id}`, method: 'DELETE', here: true }))
  if (!establishmentId) return <AdminPage title={t('menu.pos.pins')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pos.pins')} subtitle={t('pos.pin.help')} loading={mine.isPending} error={mine.error}>
      <section className="space-y-4">
        <CardTitle>{t('pos.pin.mine')}</CardTitle>
        <p role="status">{mine.data?.set_at ? t('pos.pin.setOn', { date: day(mine.data.set_at) }) : t('pos.pin.none')}</p>
        <Form key={version} onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(mine.data?.set_at ? 'pos.pin.change' : 'pos.pin.choose')}>
          <Field name="pin" type="password" inputMode="numeric" autoComplete="off" pattern="[0-9]{4,8}" minLength={4} maxLength={8} required label={t('pos.pin.new')} title={t('pos.pin.rule')} />
          <Field name="password" type="password" autoComplete="current-password" required label={t('pos.pin.password')} />
        </Form>
        <p className="text-sm text-neutral-600">{t('pos.pin.rule')}</p>
      </section>
      {manages && (
        <section className="space-y-3">
          <CardTitle>{t('pos.pin.people')}</CardTitle>
          <ErrorMessage error={list.error ?? remove.error} />
          {list.data?.length === 0 && <p>{t('pos.pin.nobody')}</p>}
          <ul className="divide-y">
            {list.data?.map((row) => (
              <li key={row.id} className="flex flex-wrap items-center justify-between gap-3">
                <span><strong>{row.name}</strong> {(['approves', 'discounts', 'offers'] as const).filter((r) => row[r]).map((r) => <Badge key={r} tone="info">{t(`pos.pin.${r}`)}</Badge>)} <span className="text-sm text-neutral-600">{t('pos.pin.setOn', { date: day(row.set_at) })}</span></span>
                <Button disabled={remove.isPending} aria-label={t('pos.pin.removeNamed', { name: row.name })} onClick={() => {
                  if (window.confirm(t('pos.pin.confirmRemove', { name: row.name }))) remove.mutate(row)
                }}>{t('pos.pin.remove')}</Button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </AdminPage>
  )
}

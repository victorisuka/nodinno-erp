import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { PROGRESS_TONES, type Board, type ExpectedOrder } from './model'

/** E130 : ce qu'on attend aujourd'hui, ce qui est en retard, ce qui bloque (Achats, 10.1). */
export function BoardPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Board>('purchasing/board')
  const title = t('menu.purchasing.board')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const board = found.data
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}
      actions={<LinkButton to="/commandes-achat">{t('menu.purchasing.orders')}</LinkButton>}>
      {board && (
        <>
          <Expected name="late" rows={board.late} />
          <Expected name="today" rows={board.today} />
          <Block name="to_approve" count={board.to_approve.length} action={canHere('purchase_order.approve') && board.to_approve.length > 0 && <LinkButton to="/a-approuver">{t('menu.approvals.inbox')}</LinkButton>}>
            {board.to_approve.map((row) => (
              <li key={row.id} className="space-y-1 py-3">
                <p className="flex flex-wrap items-center gap-2"><OrderLink {...row} />{row.late && <Badge tone="critical">{t('purchasing.board.lateAnswer')}</Badge>}</p>
                <p className="text-sm text-neutral-600">{row.title} · {t('purchasing.board.asked', { role: row.role, date: showDates(row.asked_at.slice(0, 10)) })}</p>
              </li>
            ))}
          </Block>
          <Block name="to_order" count={board.to_order} action={canHere('purchase_order.create') && board.to_order > 0 && <LinkButton to="/demandes-a-commander">{t('purchasing.requests.toOrder')}</LinkButton>}>
            <li className="py-3">{[t('purchasing.board.toOrder', { count: board.to_order }), board.to_order_urgent > 0 && t('purchasing.board.toOrderUrgent', { count: board.to_order_urgent })].filter(Boolean).join(' · ')}</li>
          </Block>
          <Expected name="to_send" rows={board.to_send} />
          <Block name="invoices" count={board.invoices.length} action={canHere('supplier_invoice.view') && board.invoices.length > 0 && <LinkButton to="/factures-fournisseurs?status=en_ecart">{t('menu.purchasing.invoices')}</LinkButton>}>
            {board.invoices.map((row) => (
              <li key={row.id} className="space-y-1 py-3">
                <p className="flex flex-wrap items-center gap-2">
                  {canHere('supplier_invoice.view') ? <Link className="font-semibold underline" to={`/factures-fournisseurs/${row.id}`}>{row.number}</Link> : <strong>{row.number}</strong>}
                  {row.asked && <Badge tone="warning">{t('purchasing.invoices.asked')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">{[row.supplier, t('purchasing.board.invoiceDays', { count: row.days }), row.amount && t('purchasing.board.inDispute', { value: amount(row.amount, row.currency) })].filter(Boolean).join(' · ')}</p>
              </li>
            ))}
          </Block>
          <Block name="credits" count={board.credits.length} action={canHere('supplier_invoice.view') && board.credits.length > 0 && <LinkButton to="/retours-fournisseurs?tab=expected">{t('purchasing.returns.tabs.expected')}</LinkButton>}>
            {board.credits.map((row) => (
              <li key={`${row.invoice_id}${row.kind}${row.return_id}`} className="space-y-1 py-3">
                <p className="flex flex-wrap items-center gap-2"><strong>{row.supplier}</strong><Badge tone={row.days > 30 ? 'critical' : 'warning'}>{t('purchasing.credits.since', { count: row.days })}</Badge></p>
                <p className="text-sm text-neutral-600">{[row.return_number ? t('purchasing.credits.forReturn', { number: row.return_number }) : t('purchasing.credits.kinds.ecart'), t('purchasing.credits.onInvoice', { number: row.invoice_number }), row.left && amount(row.left, row.currency)].filter(Boolean).join(' · ')}</p>
              </li>
            ))}
          </Block>
          {board.undated.length > 0 && <Expected name="undated" rows={board.undated} />}
        </>
      )}
    </AdminPage>
  )
}

const OrderLink = ({ id, number }: { id: string; number: string }) => <Link className="font-semibold underline" to={`/commandes-achat/${id}`}>{number}</Link>

function Block({ name, count, action, children }: { name: string; count: number; action?: React.ReactNode; children: React.ReactNode }) {
  const { t } = useTranslation()
  const title = t(`purchasing.board.${name}`)
  return (
    <section aria-label={title} className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">{title} {count > 0 && <Badge tone={name === 'late' ? 'critical' : 'info'}>{count}</Badge>}</h2>
        {action}
      </div>
      {name === 'undated' && <p className="text-sm text-neutral-600">{t('purchasing.board.undatedHelp')}</p>}
      {count === 0 ? <p className="text-neutral-600">{t(`purchasing.board.none.${name}`)}</p> : <ul className="divide-y">{children}</ul>}
    </section>
  )
}

function Expected({ name, rows }: { name: string; rows: ExpectedOrder[] }) {
  const { t } = useTranslation()
  return (
    <Block name={name} count={rows.length}>
      {rows.map((row) => (
        <li key={row.id} className="space-y-1 py-3">
          <p className="flex flex-wrap items-center gap-2">
            <OrderLink {...row} />
            {row.days > 0 && <Badge tone="critical">{t('purchasing.board.days', { count: row.days })}</Badge>}
            {row.received !== 'aucune' && <Badge tone={PROGRESS_TONES[row.received]}>{t(`purchasing.receipts.progress.${row.received}`)}</Badge>}
            {name === 'to_send' && (row.sending === 'en_attente' || row.sending === 'echec') && <Badge tone={row.sending === 'echec' ? 'critical' : 'warning'}>{t(`purchasing.orders.sendingStatuses.${row.sending}`)}</Badge>}
          </p>
          <p className="text-sm text-neutral-600">
            {[row.supplier, row.due && t('purchasing.board.due', { date: showDates(row.due) }), row.reminded_at && t('purchasing.board.reminded', { date: showDates(row.reminded_at.slice(0, 10)) })].filter(Boolean).join(' · ')}
          </p>
        </li>
      ))}
    </Block>
  )
}

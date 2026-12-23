import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Select } from '@/features/admin/shared'
import { PinPad } from './PinPad'
import { useServers } from './server'

/** Accord d'un responsable par son PIN, sur ce terminal (RG-SRV-04). */
export function Approval({ right = 'approves', ready, pending, onAgree }: { right?: 'approves' | 'discounts' | 'offers'; ready: boolean; pending: boolean; onAgree: (approval: { pin_id: string; pin: string }) => void }) {
  const { t } = useTranslation()
  const servers = useServers()
  const [approver, setApprover] = useState('')
  const people = (servers.data?.servers ?? []).filter((p) => p[right])
  return (
    <section aria-label={t('pos.voiding.approval')} className="space-y-3 border-t border-neutral-200 pt-4">
      <p>{t(people.length ? 'pos.voiding.approval' : 'pos.voiding.noApprover')}</p>
      {people.length > 0 && (
        <Select label={t('pos.voiding.approver')} value={approver} onChange={(e) => setApprover(e.target.value)}>
          <option value="" disabled>{t('pos.chooseFamily')}</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      )}
      {approver && ready && <PinPad label={t('pos.pin.codeOf', { name: people.find((p) => p.id === approver)?.name })} submit={t('pos.voiding.agree')} pending={pending} onSubmit={(pin) => onAgree({ pin_id: approver, pin })} />}
      {approver && !ready && <p>{t('pos.voiding.reasonFirst')}</p>}
    </section>
  )
}

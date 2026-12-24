import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Field } from '@/components/ui'
import { accountText, findAccount } from './draft'
import type { Account } from './model'


/** Un compte tapé, avec les propositions qui conviennent à ce champ. */
export function AccountField({ label, value, onChange, accounts, required = true }: {
  label: string; value: string; onChange: (text: string) => void; accounts: Account[]; required?: boolean
}) {
  const { t } = useTranslation()
  const listId = useId()
  const wrong = value.trim() !== '' && !findAccount(value, accounts)
  return (
    <div>
      <Field label={label} list={listId} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)} required={required} aria-invalid={wrong || undefined} />
      <datalist id={listId} className="hidden">{accounts.map((a) => <option key={a.id} value={accountText(a)} />)}</datalist>
      {wrong && <p className="mt-1 text-xs text-red-700">{t('accounting.asset.unknownAccount')}</p>}
    </div>
  )
}

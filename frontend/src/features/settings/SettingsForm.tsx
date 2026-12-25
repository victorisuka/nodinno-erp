import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage } from '@/components/ui'
import type { components } from '@/api/schema'

export type Setting = components['schemas']['Setting']
type Change = { values: Record<string, unknown>; locks: Record<string, boolean> }

/** E26 : valeurs d'un niveau, avec l'origine de la valeur effective et les verrous. */
export function SettingsForm({
  rows,
  canEdit,
  canLock,
  pending,
  error,
  onSave,
}: {
  rows: Setting[]
  canEdit: boolean
  canLock: boolean
  pending: boolean
  error: unknown
  onSave: (change: Change) => void
}) {
  const { t } = useTranslation()
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [locks, setLocks] = useState<Record<string, boolean>>({})

  /** Un nombre que personne n'a fixé se dit. */
  const effective = (row: Setting) => (row.type === 'decimal' && row.value === '' ? t('settings.notSet') : String(row.value))

  function input(row: Setting) {
    const current = row.key in values ? values[row.key] : row.own
    const set = (value: unknown) => setValues({ ...values, [row.key]: value })
    const disabled = !canEdit || row.locked_above
    const label = t(row.label)
    if (row.type === 'boolean') {
      return (
        <input type="checkbox" aria-label={label} disabled={disabled}
          checked={Boolean(current ?? row.value)} onChange={(e) => set(e.target.checked)} />
      )
    }
    if (row.type === 'choice') {
      return (
        <select aria-label={label} disabled={disabled} value={String(current ?? '')}
          onChange={(e) => set(e.target.value || null)} className="rounded border border-neutral-400 px-2 py-1">
          <option value="">{t('settings.inherit', { value: String(row.value) })}</option>
          {row.choices.map((choice) => (
            <option key={choice} value={choice}>{choice}</option>
          ))}
        </select>
      )
    }
    return (
      <input
        aria-label={label}
        disabled={disabled}
        type={row.type === 'integer' ? 'number' : row.type === 'secret' ? 'password' : 'text'}
        min={row.minimum ?? undefined}
        max={row.type === 'integer' ? (row.maximum ?? undefined) : undefined}
        placeholder={row.type === 'secret' ? '' : t('settings.inherit', { value: effective(row) })}
        inputMode={row.type === 'decimal' ? 'decimal' : undefined}
        value={row.type === 'secret' && !(row.key in values) ? '' : String(current ?? '')}
        onChange={(e) => {
          const text = e.target.value
          set(text === '' ? null : row.type === 'integer' ? Number(text) : row.type === 'decimal' ? text.replace(',', '.') : text)
        }}
        className="w-40 rounded border border-neutral-400 px-2 py-1"
      />
    )
  }

  if (rows.length === 0) return <p>{t('settings.none')}</p>
  return (
    <div className="space-y-3">
      <ul className="divide-y">
        {rows.map((row) => (
          <li key={row.key} className="space-y-1 py-2">
            <div className="font-medium">{t(row.label)}</div>
            <div className="flex flex-wrap items-center gap-3">
              {input(row)}
              {canLock && row.levels.includes('etablissement') && (
                <label className="flex gap-1 text-sm">
                  <input type="checkbox" checked={locks[row.key] ?? row.locked}
                    onChange={(e) => setLocks({ ...locks, [row.key]: e.target.checked })} />
                  {t('settings.lock')}
                </label>
              )}
            </div>
            <div className="text-sm text-neutral-600">
              {t('settings.effective', {
                value: row.type === 'secret' ? (row.value ? '••••' : '—') : effective(row),
                origin: t(`settings.origin.${row.origin}`),
              })}
              {row.locked_above && ` · ${t('settings.lockedAbove')}`}
              {row.stricter && ` · ${t('settings.stricter')}`}
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={error} />
      {canEdit && (
        <Button variant="primary" disabled={pending} onClick={() => onSave({ values, locks })}>
          {t('profile.save')}
        </Button>
      )}
    </div>
  )
}

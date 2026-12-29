import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { BirthdayFields } from './BirthdayFields'
import { FAMILIES, type Birthday } from './model'

/** Pré-enregistrement : le client choisit, rien n'est coché d'avance. */
export function Wishes({ asked, chosen, onChoose, birthday, onBirthday }: {
  asked: components['schemas']['PreRegistrationWishes']
  chosen: string[]
  onChoose: (codes: string[]) => void
  birthday: Partial<Birthday>
  onBirthday: (value: Partial<Birthday>) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="space-y-4 border-t border-neutral-200 pt-4">
      <p className="text-sm">{t('preferences.wishes')}</p>
      {FAMILIES.map((family) => {
        const rows = asked.preferences.filter((row) => row.family === family)
        return rows.length > 0 && (
          <fieldset key={family}>
            <legend className="text-sm font-medium text-neutral-700">{t(`preferences.families.${family}`)}</legend>
            {rows.map((row) => (
              <label key={row.code} className="flex items-center gap-2 py-1.5">
                <input type="checkbox" checked={chosen.includes(row.code)} onChange={() => onChoose(chosen.includes(row.code) ? chosen.filter((c) => c !== row.code) : [...chosen, row.code])} /> {row.label}
              </label>
            ))}
          </fieldset>
        )
      })}
      {asked.birthday && (
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium text-neutral-700">{t('preferences.birthday')}</legend>
          <BirthdayFields value={birthday} onChange={onBirthday} />
          <p className="text-sm text-neutral-600">{t('preferences.birthdayHelp')}</p>
        </fieldset>
      )}
    </div>
  )
}

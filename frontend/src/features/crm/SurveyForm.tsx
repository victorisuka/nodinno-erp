import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { noThemes, VARIANTS, type Survey, type Theme } from './surveys'

/** Trois thèmes écrits par l'hôtel. En service, seuls le nom et le lien d'avis changent encore. */
export function SurveyForm({ row, onDone }: { row?: Survey; onDone: (row: Survey) => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(row?.name ?? '')
  const [variant, setVariant] = useState<string>(row?.variant ?? 'sejour')
  const [themes, setThemes] = useState<Theme[]>(row?.themes ?? noThemes())
  const [review_url, setUrl] = useState(row?.review_url ?? '')
  const frozen = !!row && row.status !== 'brouillon'
  const save = useOrgMutation<Survey, void>(() => (row
    ? { path: `crm/surveys/${row.id}`, method: 'PUT', here: true, body: { name, themes, review_url, version: row.version } }
    : { path: 'crm/surveys', here: true, body: { name, variant, themes, review_url } }), onDone)
  const set = (rank: number, code: keyof Theme, text: string) => setThemes(themes.map((x, i) => (i === rank ? { ...x, [code]: text } : x)))
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label={t('surveys.name')} value={name} required maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} />
        {!row && (
          <Select label={t('surveys.variant')} value={variant} onChange={(e) => setVariant(e.target.value)}>
            {VARIANTS.map((v) => <option key={v} value={v}>{t(`surveys.variants.${v}`)}</option>)}
          </Select>
        )}
      </div>
      {!frozen && (
        <fieldset className="space-y-3">
          <legend className="text-sm font-medium text-neutral-700">{t('surveys.themes')}</legend>
          <p className="text-sm text-neutral-600">{t('surveys.themesHelp')}</p>
          {themes.map((theme, rank) => (
            // Un thème n'a que son rang.
            <div key={rank} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label={t('surveys.themeIn', { n: rank + 1, language: t('languages.fr') })} value={theme.fr} maxLength={60} autoComplete="off" onChange={(e) => set(rank, 'fr', e.target.value)} />
              <Field label={t('surveys.themeIn', { n: rank + 1, language: t('languages.en') })} value={theme.en} maxLength={60} autoComplete="off" onChange={(e) => set(rank, 'en', e.target.value)} />
            </div>
          ))}
        </fieldset>
      )}
      <Field label={t('surveys.reviewUrl')} type="url" placeholder="https://" value={review_url} maxLength={500} onChange={(e) => setUrl(e.target.value)} />
      <p className="text-sm text-neutral-600">{t('surveys.reviewUrlHelp')}</p>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={!name.trim() || save.isPending}>{t('surveys.save')}</Button>
    </form>
  )
}

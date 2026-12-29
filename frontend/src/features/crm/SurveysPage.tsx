import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, CardTitle } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { CrmPage } from './shared'
import { SurveyForm } from './SurveyForm'
import { SURVEY_TONES, type Survey } from './surveys'

/** Questionnaires de l'établissement (9.1). */
export function SurveysPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere, establishmentId } = useOrganisation()
  const list = useHereQuery<Survey[]>('crm/surveys')
  const [creating, setCreating] = useState(false)
  return (
    <CrmPage title={t('surveys.title')} subtitle={t('surveys.help')} back="/avis" loading={list.isPending && !!establishmentId} error={list.error}
      actions={canHere('guest_review.manage') && <Button variant={creating ? 'secondary' : 'primary'} onClick={() => setCreating(!creating)}>{t(creating ? 'common.cancel' : 'surveys.new')}</Button>}>
      {creating && <section className="space-y-4"><CardTitle>{t('surveys.new')}</CardTitle><SurveyForm onDone={(row) => navigate(`/questionnaires/${row.id}`)} /></section>}
      <section>
        {list.data?.length === 0 && <p>{t('surveys.none')}</p>}
        <ul className="divide-y">
          {list.data?.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
              <span>
                <Link className="font-medium underline" to={`/questionnaires/${row.id}`}>{row.name}</Link>
                <span className="block text-sm text-neutral-600">{t(`surveys.variants.${row.variant}`)} · {row.themes.map((x) => x.fr || x.en).filter(Boolean).join(', ')}</span>
              </span>
              <Badge tone={SURVEY_TONES[row.status]}>{t(`surveys.statuses.${row.status}`)}</Badge>
            </li>
          ))}
        </ul>
      </section>
    </CrmPage>
  )
}

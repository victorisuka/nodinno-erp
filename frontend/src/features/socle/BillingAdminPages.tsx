import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation, useOrgQuery, type LegalEntity, type Paginated } from '@/features/admin/api'
import { AdminPage, LanguageSelect, Select } from '@/features/admin/shared'
import { openPdf } from './billing'

type Approval = components['schemas']['Approval']
type Template = components['schemas']['Template']

/** Demandes de remise au-delà du plafond, à approuver par un responsable (décision A4). */
export function ApprovalsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<Approval[]>('socle/approvals')
  const decide = useOrgMutation<Approval, { id: string; action: string }>(({ id, action }) => ({
    path: `socle/approvals/${id}/${action}`,
    here: true,
  }))
  if (!establishmentId) {
    return <AdminPage title={t('menu.socle.approvals')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  return (
    <AdminPage title={t('menu.socle.approvals')} loading={list.isPending} error={list.error}>
      {list.data?.length === 0 && <p>{t('approvals.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((item) => (
          <li key={item.id} className="space-y-1 py-2">
            <p>
              {t('approvals.discount', { value: Number(item.value) })} · {item.invoice} ·{' '}
              <Link to={`/factures/${item.object_id}`} className="underline">{t('approvals.open')}</Link>
            </p>
            {item.reason && <p className="text-sm text-neutral-600">{item.reason}</p>}
            <div className="flex gap-2">
              <Button variant="primary" onClick={() => decide.mutate({ id: item.id, action: 'approve' })}>{t('approvals.approve')}</Button>
              <Button variant="danger" onClick={() => decide.mutate({ id: item.id, action: 'refuse' })}>{t('approvals.refuse')}</Button>
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={decide.error} />
    </AdminPage>
  )
}

/** Documents qui existent aussi en anglais (décisions 0036 et 0037). */
const TRANSLATED = ['facture', 'avoir', 'confirmation', 'relance', 'releve', 'bon_cadeau', 'bon_commande', 'devis']

/** E56 : modèles de documents par entité juridique ; chaque publication crée une version. */
export function TemplatesPage() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const entities = useOrgQuery<Paginated<LegalEntity>>('legal-entities')
  const templates = useHereQuery<Template[]>('socle/document-templates')
  const [entityId, setEntityId] = useState('')
  const [docType, setDocType] = useState('facture')
  const [language, setLanguage] = useState('fr')
  const [previewError, setPreviewError] = useState<unknown>(null)
  const chosen = entityId || entities.data?.results[0]?.id || ''
  const current = templates.data?.find((tpl) => tpl.legal_entity_id === chosen && tpl.doc_type === docType && tpl.language === language)
  const publish = useOrgMutation<Template, Record<string, string>>((content) => ({
    path: 'socle/document-templates',
    body: { legal_entity_id: chosen, doc_type: docType, language, content },
    here: true,
  }))
  const fields = ['header', 'bank_details', 'conditions', 'thanks', 'footer'] as const

  if (!establishmentId) {
    return <AdminPage title={t('menu.socle.templates')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  return (
    <AdminPage title={t('menu.socle.templates')} loading={templates.isPending} error={templates.error}>
      <Select label={t('establishment.entity')} value={chosen} onChange={(e) => setEntityId(e.target.value)}>
        {entities.data?.results.map((entity) => <option key={entity.id} value={entity.id}>{entity.legal_name}</option>)}
      </Select>
      <Select label={t('templates.document')} value={docType} onChange={(e) => { setDocType(e.target.value); setLanguage('fr') }}>
        {['facture', 'avoir', 'confirmation', 'relance', 'releve', 'bon_cadeau', 'bon_commande', 'devis', 'fiche_enregistrement'].map((d) => <option key={d} value={d}>{t(`templates.documents.${d}`)}</option>)}
      </Select>
      {TRANSLATED.includes(docType) && (
        <LanguageSelect label={t('templates.language')} value={language} onChange={(e) => setLanguage(e.target.value)} />
      )}
      <p className="text-sm">
        {current ? t('templates.version', { version: current.version }) : t(language === 'en' ? 'templates.noneEnglish' : 'templates.none')}
      </p>
      <p className="text-sm text-neutral-600">{t('templates.mandatory')}</p>
      <Form key={`${chosen}-${docType}-${language}-${current?.version ?? 0}`} onSubmit={publish.mutate} pending={publish.isPending} error={publish.error} submit={t('templates.publish')}>
        {fields.map((name) => (
          <Field key={name} name={name} label={t(`templates.fields.${name}`)} defaultValue={current?.content[name] ?? ''} />
        ))}
        <Field name="color" label={t('templates.fields.color')} placeholder="#1f2937" defaultValue={current?.content.color ?? ''} />
      </Form>
      {['facture', 'avoir'].includes(docType) && <Button
        onClick={() => {
          const form = document.querySelector<HTMLFormElement>('main form')
          const content = form ? Object.fromEntries(new FormData(form)) : {}
          openPdf('socle/document-templates/preview', { organisationId, establishmentId }, { legal_entity_id: chosen, language, content }).catch(setPreviewError)
        }}
      >
        {t('templates.preview')}
      </Button>}
      <ErrorMessage error={previewError} />
      {publish.isSuccess && <p role="status">{t('templates.published')}</p>}
    </AdminPage>
  )
}

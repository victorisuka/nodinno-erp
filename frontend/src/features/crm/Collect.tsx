import { useMutation } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import i18n, { english } from '@/i18n'
import { Questions } from './Questions'
import { toSend, type Answers, type Question } from './model'

const METHODS = ['tablette', 'papier', 'telephone'] as const
type Method = (typeof METHODS)[number]

/** Recueillir : le client répond sur la tablette, sur une fiche signée, ou au téléphone (5.2). */
export function Collect({ customerId, onClose }: { customerId: string; onClose: (done: boolean) => void }) {
  const { t } = useTranslation()
  const context = useOrganisation()
  const [method, setMethod] = useState<Method>('tablette')
  const [language, setLanguage] = useState('')
  const [answers, setAnswers] = useState<Answers>({})
  const [handed, setHanded] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const base = `crm/profiles/${customerId}/consents`
  const asked = useHereQuery<Question[]>(`${base}/questions${language ? `?language=${language}` : ''}`)
  const questions = (asked.data ?? []).map((q) => ({ ...q, choices: q.choices.map((c) => ({ ...c, label: c.value })) }))
  const sent = toSend(questions, answers)
  const record = useOrgMutation<unknown, string | null>((paper) => ({ path: base, here: true, body: { method, paper_id: paper, answers: sent } }), () => onClose(true))
  const save = useMutation({
    mutationFn: async () => {
      let paper: string | null = null
      if (method === 'papier' && file) {
        const form = new FormData()
        form.set('file', file)
        paper = (await upload<{ id: string }>(`${base}/papers`, context, form)).id
      }
      return record.mutateAsync(paper)
    },
  })
  const choose = (next: Method) => { setMethod(next); setAnswers({}); save.reset() }
  const list = <Questions questions={questions} answers={answers} onChange={setAnswers} />
  if (asked.isPending) return <Loading />
  if (asked.data?.length === 0) {
    return <div className="space-y-2"><p role="status">{t('crm.noText')}</p><Button onClick={() => onClose(false)}>{t('common.close')}</Button></div>
  }
  if (handed) {
    const lang = (language || questions[0]?.language) === 'en' ? 'en' : 'fr'
    return (
      <I18nextProvider i18n={lang === 'en' ? english : i18n}>
        <ClientScreen lang={lang} error={save.error} pending={save.isPending} ready={sent.length > 0} onSave={() => save.mutate()} onBack={() => { setHanded(false); setAnswers({}); save.reset() }}>{list}</ClientScreen>
      </I18nextProvider>
    )
  }
  return (
    <div className="space-y-4 rounded border border-neutral-200 p-4">
      <div className="form-grid">
        <Select label={t('crm.method')} value={method} onChange={(e) => choose(e.target.value as Method)}>
          {METHODS.map((m) => <option key={m} value={m}>{t(`crm.methods.${m}`)}</option>)}
        </Select>
        <Select label={t('crm.language')} value={language} onChange={(e) => { setLanguage(e.target.value); setAnswers({}) }}>
          <option value="">{t('crm.languageOfClient')}</option>
          {['fr', 'en'].map((code) => <option key={code} value={code}>{t(`languages.${code}`)}</option>)}
        </Select>
      </div>
      <p className="text-sm text-neutral-600">{t(`crm.methodHelp.${method}`)}</p>
      <ErrorMessage error={asked.error} />
      {method === 'tablette' ? (
        <div className="flex gap-2">
          <Button variant="primary" onClick={() => setHanded(true)}>{t('crm.handTablet')}</Button>
          <Button onClick={() => onClose(false)}>{t('common.cancel')}</Button>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
          {method === 'papier' && <Field label={t('crm.signedPaper')} type="file" accept="application/pdf,image/jpeg,image/png" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} />}
          {list}
          <ErrorMessage error={save.error} />
          <div className="flex gap-2">
            <Button type="submit" disabled={sent.length === 0 || save.isPending}>{t('crm.record')}</Button>
            <Button onClick={() => onClose(false)}>{t('common.cancel')}</Button>
          </div>
        </form>
      )}
    </div>
  )
}

/** Plein écran, tourné vers le client : ni son nom, ni le reste de la fiche. */
function ClientScreen({ lang, error, pending, ready, onSave, onBack, children }: {
  lang: string; error: unknown; pending: boolean; ready: boolean; onSave: () => void; onBack: () => void; children: React.ReactNode
}) {
  const { t } = useTranslation()
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal?.() }, [])
  return (
    <dialog ref={dialog} open={typeof HTMLDialogElement.prototype.showModal !== 'function' || undefined} lang={lang} aria-label={t('preferences.title')}
      onCancel={(e) => { e.preventDefault(); onBack() }} className="m-0 h-dvh max-h-none w-screen max-w-none overflow-y-auto bg-white p-6 text-lg">
      <div className="mx-auto max-w-2xl space-y-6">
        <h1 className="text-2xl font-semibold">{t('preferences.title')}</h1>
        <p>{t('preferences.free')}</p>
        {children}
        <ErrorMessage error={error} />
        <div className="flex flex-wrap gap-3">
          <Button variant="primary" className="min-h-12 px-6" disabled={!ready || pending} onClick={onSave}>{t('preferences.save')}</Button>
          <Button className="min-h-12 px-6" onClick={onBack}>{t('preferences.leave')}</Button>
        </div>
      </div>
    </dialog>
  )
}

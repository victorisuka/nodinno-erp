import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { useParams, useSearchParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Button, ErrorMessage, Page } from '@/components/ui'
import i18n, { english } from '@/i18n'
import { PURPOSES, keyOf, type Answers, type Preferences, type State } from './model'
import { YesNo } from './Questions'

/** Centre de préférences : la page du client, sans compte (E252). */
export function PreferencesPage() {
  const [search, setSearch] = useSearchParams()
  const lang = search.get('lang') === 'en' ? 'en' : 'fr'
  useEffect(() => {
    document.documentElement.lang = lang
    return () => { document.documentElement.lang = 'fr' }
  }, [lang])
  return (
    <I18nextProvider i18n={lang === 'en' ? english : i18n}>
      <Choices lang={lang} onSwitch={() => setSearch(lang === 'en' ? {} : { lang: 'en' }, { replace: true })} />
    </I18nextProvider>
  )
}

/** Ce que le client a déjà dit ; une question jamais posée, ou à renouveler, reste vide. */
const said = (state: State) => (state === 'accord' ? 'accord' : state === 'aucun' || state === 'a_renouveler' ? undefined : 'refus')

function Choices({ lang, onSwitch }: { lang: string; onSwitch: () => void }) {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const client = useQueryClient()
  const path = `crm/public/preferences/${encodeURIComponent(token)}`
  const extraHeaders = { 'Accept-Language': lang }
  const [changes, setChanges] = useState<Answers>({})
  const shown = useQuery({ queryKey: ['preferences', token, lang], queryFn: () => request<Preferences>(path, { extraHeaders }), retry: false })
  const send = useMutation({
    mutationFn: (body: object) => request<null>(path, { method: 'POST', extraHeaders, body }),
    onSuccess: async () => { setChanges({}); await client.invalidateQueries({ queryKey: ['preferences', token] }) },
  })
  const data = shown.data
  const lines = (data?.contacts ?? []).flatMap((c) => c.lines.map((l) => ({ ...l, contact_id: c.contact_id, label: c.label, key: keyOf(l.purpose, c.contact_id, l.channel) })))
  const changed = lines.filter((l) => changes[l.key] && changes[l.key] !== said(l.state))
  const textOf = (purpose: string) => data?.texts.find((x) => x.purpose === purpose)
  const save = () => send.mutate({
    answers: changed.filter((l) => changes[l.key] === 'accord').map((l) => ({ contact_id: l.contact_id, channel: l.channel, text_id: textOf(l.purpose)?.text_id })),
    withdrawals: changed.filter((l) => changes[l.key] === 'refus').map((l) => ({ contact_id: l.contact_id, channel: l.channel, purpose: l.purpose })),
  })
  const closed = [shown.error, send.error].some((e) => e instanceof ApiError && e.code === 'LIEN_INVALIDE')
  return (
    <Page title={data ? data.hotel : t('preferences.title')}>
      <button type="button" className="text-sm underline" lang={lang === 'en' ? 'fr' : 'en'} onClick={onSwitch}>{t('preferences.otherLanguage')}</button>
      {shown.isPending && <p role="status">{t('common.loading')}</p>}
      {closed ? <p role="alert">{t('preferences.closed')}</p> : <ErrorMessage error={shown.error ?? send.error} />}
      {data && !closed && (
        <>
          {send.isSuccess && changed.length === 0 && <p role="status" className="rounded border border-emerald-600 bg-emerald-50 p-3">{t('preferences.saved')}</p>}
          <p>{t('preferences.intro')}</p>
          <Button className="min-h-12 w-full" disabled={send.isPending} onClick={() => send.mutate({ everything: true })}>{t('preferences.stopAll')}</Button>
          {lines.length === 0 && <p>{t('preferences.nothing')}</p>}
          {PURPOSES.map((purpose) => {
            const own = lines.filter((l) => l.purpose === purpose)
            if (own.length === 0) return null
            return (
              <section key={purpose} className="space-y-3 border-t border-neutral-200 pt-4">
                <h2 className="font-semibold">{t(`preferences.purposes.${purpose}`)}</h2>
                {textOf(purpose) && <p className="whitespace-pre-line">{textOf(purpose)?.body}</p>}
                <ul className="space-y-3">
                  {own.map((l) => (
                    <YesNo key={l.key} label={`${t(`preferences.channels.${l.channel}`)} · ${l.label}`} named={t(`preferences.purposes.${purpose}`)}
                      value={changes[l.key] ?? said(l.state)} noYes={!l.may_accept} onChange={(value) => { send.reset(); setChanges((old) => ({ ...old, [l.key]: value })) }} />
                  ))}
                </ul>
                {own.some((l) => !l.may_accept && l.state === 'oppose') && <p className="text-sm text-neutral-600">{t('preferences.onlyThere')}</p>}
              </section>
            )
          })}
          {lines.length > 0 && <Button variant="primary" className="min-h-12 w-full" disabled={changed.length === 0 || send.isPending} onClick={save}>{t('preferences.save')}</Button>}
        </>
      )}
    </Page>
  )
}

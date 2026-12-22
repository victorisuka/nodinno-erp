import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate, useParams } from 'react-router'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import {
  useOrganisation,
  useOrgMutation,
  useOrgQuery,
  type Establishment,
  type ModuleState,
} from './api'
import {
  EstablishmentSequences,
  EstablishmentSettings,
} from '@/features/settings/EstablishmentSections'
import { imageUrl, upload } from '@/features/socle/billing'
import { AdminPage } from './shared'

/** E17 : fiche établissement (général, cycle de vie, modules). */
export function EstablishmentPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const establishment = useOrgQuery<Establishment>(`establishments/${id}`)
  return (
    <AdminPage
      title={establishment.data?.name ?? t('menu.establishments')}
      back="/etablissements"
      loading={establishment.isPending}
      error={establishment.error}
    >
      {establishment.data && (
        <>
          <General key={establishment.data.version} establishment={establishment.data} />
          <DocumentLogo establishment={establishment.data} />
          <Lifecycle establishment={establishment.data} />
          <Modules establishment={establishment.data} />
          <EstablishmentSettings id={establishment.data.id} />
          <EstablishmentSequences id={establishment.data.id} />
        </>
      )}
    </AdminPage>
  )
}

function General({ establishment }: { establishment: Establishment }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const readOnly = establishment.status === 'ferme' || !can('establishment.edit')
  const save = useOrgMutation<Establishment, Record<string, string>>((values) => ({
    path: `establishments/${establishment.id}`,
    method: 'PATCH',
    body: { ...values, version: establishment.version },
  }))
  return (
    <section className="space-y-2">
      <p>
        {establishment.code} · {t(`establishmentType.${establishment.type}`)} ·{' '}
        <strong>{t(`establishmentStatus.${establishment.status}`)}</strong>
      </p>
      <fieldset disabled={readOnly}>
        <Form
          onSubmit={save.mutate}
          pending={save.isPending}
          error={save.error}
          submit={t('profile.save')}
        >
          <Field name="name" label={t('establishment.name')} defaultValue={establishment.name} />
          <Field
            name="address"
            label={t('establishment.address')}
            defaultValue={establishment.address}
          />
          <Field name="phone" label={t('establishment.phone')} defaultValue={establishment.phone} />
          <Field
            name="email"
            type="email"
            label={t('login.email')}
            defaultValue={establishment.email}
          />
          <Field
            name="timezone"
            label={t('establishment.timezone')}
            defaultValue={establishment.timezone}
          />
          <Field
            name="main_currency"
            label={t('establishment.currency')}
            defaultValue={establishment.main_currency}
            maxLength={3}
          />
          <Field
            name="cutover_time"
            type="time"
            label={t('establishment.cutover')}
            defaultValue={establishment.cutover_time?.slice(0, 5)}
          />
        </Form>
      </fieldset>
      {save.isSuccess && <p role="status">{t('establishment.saved')}</p>}
    </section>
  )
}

/** Logo imprimé sur les documents (0044). */
function DocumentLogo({ establishment }: { establishment: Establishment }) {
  const { t } = useTranslation()
  const { can, organisationId } = useOrganisation()
  const queryClient = useQueryClient()
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const path = `establishments/${establishment.id}/logo`
  const context = { organisationId, establishmentId: null }
  const shown = useQuery({
    queryKey: ['logo', organisationId, establishment.logo_id],
    queryFn: () => imageUrl(path, context),
    enabled: !!establishment.logo_id,
    staleTime: Infinity,
  })
  const remove = useOrgMutation(() => ({ path, method: 'DELETE' }))
  const editable = establishment.status !== 'ferme' && can('establishment.edit')
  async function send(file: File) {
    setBusy(true)
    setError(null)
    remove.reset()
    const form = new FormData()
    form.append('file', file)
    try {
      await upload(path, context, form)
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('establishment.logo.title')}</h2>
      <p className="text-sm">{t('establishment.logo.help')}</p>
      {establishment.logo_id && shown.data && (
        <img src={shown.data} alt={t('establishment.logo.alt', { name: establishment.name })}
          className="max-h-24 max-w-60 rounded border border-neutral-300 bg-white p-2" />
      )}
      {!establishment.logo_id && <p>{t('establishment.logo.none')}</p>}
      <ErrorMessage error={error ?? shown.error ?? remove.error} />
      {editable && (
        <div className="flex flex-wrap items-center gap-3">
          <label className="text-sm">
            {t(establishment.logo_id ? 'establishment.logo.replace' : 'establishment.logo.choose')}{' '}
            <input type="file" accept="image/png,image/jpeg" disabled={busy}
              className="file:mx-2 file:cursor-pointer file:rounded-md file:border file:border-neutral-300 file:bg-white file:px-3 file:py-2 file:font-medium"
              onChange={(e) => { const file = e.target.files?.[0]; if (file) void send(file); e.target.value = '' }} />
          </label>
          {establishment.logo_id && (
            <Button disabled={remove.isPending} onClick={() => {
              if (window.confirm(t('establishment.logo.confirmRemove'))) remove.mutate(undefined)
            }}>{t('establishment.logo.remove')}</Button>
          )}
        </div>
      )}
    </section>
  )
}

function Lifecycle({ establishment }: { establishment: Establishment }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const navigate = useNavigate()
  const base = `establishments/${establishment.id}`
  const closable = ['actif', 'suspendu'].includes(establishment.status ?? '')
  const blockers = useOrgQuery<{ blockers: string[] }>(
    `${base}/closure-check`,
    closable && can('establishment.close'),
  )
  const act = useOrgMutation<unknown, string>((name) => ({ path: `${base}/${name}` }))
  const remove = useOrgMutation(
    () => ({ path: base, method: 'DELETE' }),
    () => navigate('/etablissements'),
  )
  const actions = [
    {
      name: 'activate',
      show: ['brouillon', 'suspendu'].includes(establishment.status ?? '') && can('establishment.edit'),
    },
    { name: 'suspend', show: establishment.status === 'actif' && can('establishment.suspend') },
    {
      name: 'close',
      show: closable && can('establishment.close') && blockers.data?.blockers.length === 0,
    },
  ].filter((a) => a.show)

  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('establishment.lifecycle')}</h2>
      <div className="flex flex-wrap gap-2">
        {actions.map(({ name }) => (
          <Button
            key={name}
            disabled={act.isPending}
            onClick={() => {
              if (window.confirm(t(`establishment.confirm.${name}`, { name: establishment.name })))
                act.mutate(name)
            }}
          >
            {t(`establishment.actions.${name}`)}
          </Button>
        ))}
        {establishment.status === 'brouillon' && can('establishment.create') && (
          <Button
            variant="danger"
            onClick={() => {
              if (window.confirm(t('establishment.confirm.delete', { name: establishment.name })))
                remove.mutate(undefined)
            }}
          >
            {t('establishment.actions.delete')}
          </Button>
        )}
      </div>
      {!!blockers.data?.blockers.length && (
        <div role="status">
          <p>{t('establishment.blockers')}</p>
          <ul className="list-disc pl-5">
            {blockers.data.blockers.map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        </div>
      )}
      <ErrorMessage error={act.error ?? remove.error} />
    </section>
  )
}

function Modules({ establishment }: { establishment: Establishment }) {
  const { t } = useTranslation()
  const { can } = useOrganisation()
  const location = useLocation()
  const suggested: string[] = location.state?.suggested ?? []
  const base = `establishments/${establishment.id}/modules`
  const list = useOrgQuery<ModuleState[]>(base, can('module.view'))
  const change = useOrgMutation<unknown, { code: string; action: string; deps?: boolean }>(
    ({ code, action, deps }) => ({
      path: `${base}/${code}/${action}`,
      body: action === 'activate' ? { with_dependencies: !!deps } : {},
    }),
  )
  const closed = establishment.status === 'ferme'

  function run(code: string, action: string) {
    const name = t(`modules.${code}`)
    if (action !== 'activate' && !window.confirm(t(`moduleConfirm.${action}`, { name }))) return
    change.mutate(
      { code, action },
      {
        onError: (error) => {
          // RG-MOD-02 : on propose d'activer d'abord les dépendances manquantes.
          if (
            error instanceof ApiError &&
            error.code === 'DEPENDANCE_MANQUANTE' &&
            window.confirm(`${error.message} ${t('moduleConfirm.dependencies')}`)
          ) {
            change.mutate({ code, action, deps: true })
          }
        },
      },
    )
  }

  if (!can('module.view')) return null
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('menu.modules')}</h2>
      {suggested.length > 0 && (
        <p role="status">
          {t('establishment.suggested', {
            list: suggested.map((code) => t(`modules.${code}`)).join(', '),
          })}
        </p>
      )}
      <ErrorMessage error={list.error ?? change.error} />
      <ul className="divide-y">
        {list.data
          ?.filter((m) => m.subscribed || m.state !== 'inactif')
          .map((module) => (
            <li key={module.code} className="flex items-center justify-between gap-2 py-2">
              <span>
                {t(`modules.${module.code}`)} · {t(`moduleState.${module.state}`)}
                {!module.compatible && ` · ${t('moduleState.incompatible')}`}
              </span>
              {!closed && (
                <span className="flex gap-2">
                  {module.state !== 'actif' &&
                    module.subscribed &&
                    module.compatible &&
                    can('module.activate') && (
                      <button
                        type="button"
                        className="underline"
                        onClick={() => run(module.code, 'activate')}
                      >
                        {t('moduleActions.activate')}
                      </button>
                    )}
                  {module.state === 'actif' && can('module.deactivate') && (
                    <button
                      type="button"
                      className="underline"
                      onClick={() => run(module.code, 'read-only')}
                    >
                      {t('moduleActions.read-only')}
                    </button>
                  )}
                  {module.state === 'lecture_seule' && can('module.deactivate') && (
                    <button
                      type="button"
                      className="underline"
                      onClick={() => run(module.code, 'deactivate')}
                    >
                      {t('moduleActions.deactivate')}
                    </button>
                  )}
                </span>
              )}
            </li>
          ))}
      </ul>
      {list.data?.every((m) => !m.subscribed) && <p>{t('moduleState.noneSubscribed')}</p>}
    </section>
  )
}

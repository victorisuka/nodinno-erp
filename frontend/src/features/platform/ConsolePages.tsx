import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form, Loading, Page } from '@/components/ui'
import { AppShell } from '@/features/shell/AppShell'
import { Select } from '@/features/admin/shared'
import type { Me } from '@/features/auth/api'
import { SettingsForm, type Setting } from '@/features/settings/SettingsForm'

type Schemas = components['schemas']
type OrganisationRow = Schemas['OrganisationRow']
type Subscription = Schemas['Subscription']
type Staff = Schemas['Staff']
type CatalogueModule = Schemas['CatalogueModule']
type PlatformPermission = Schemas['PlatformPermission']
type AuditRow = Schemas['AuditRow']

/** Console de l'équipe Nodinno : routes /platform, sans organisation (spécifications 12.7). */
function usePlatformQuery<T>(path: string) {
  return useQuery({ queryKey: ['platform', path], queryFn: () => request<T>(`platform/${path}`) })
}

function usePlatformMutation<T, V>(
  call: (values: V) => { path: string; method?: string; body?: unknown },
  onSuccess?: (data: T) => void,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (values: V) => {
      const { path, method = 'POST', body = {} } = call(values)
      return request<T>(`platform/${path}`, { method, body })
    },
    onSuccess: async (data) => {
      await queryClient.invalidateQueries({ queryKey: ['platform'] })
      onSuccess?.(data)
    },
  })
}

function ConsolePage({
  title,
  back,
  loading,
  error,
  children,
}: {
  title: string
  back?: string
  loading?: boolean
  error?: unknown
  children?: ReactNode
}) {
  const { t } = useTranslation()
  const needsMfa = error instanceof ApiError && error.code === 'MFA_REQUISE'
  return (
    <Page title={title} back={back}>
      <p className="rounded bg-amber-100 px-3 py-2 text-sm">{t('console.banner')}</p>
      {loading && <Loading />}
      {needsMfa ? (
        <p role="alert">
          {t('home.mfaRequired')}{' '}
          <Link to="/profil" className="underline">{t('profile.title')}</Link>
        </p>
      ) : (
        <ErrorMessage error={error} />
      )}
      {!loading && !error && children}
    </Page>
  )
}

/** Réserve la console au personnel ; le serveur revérifie chaque droit. */
export function RequireStaff({ me, children }: { me: Me; children: ReactNode }) {
  const { t } = useTranslation()
  if (!me.is_platform_staff) return <Navigate to="/" replace />
  const items = consoleScreens(me).map(([route, label]) => ({ route, label }))
  return (
    <AppShell me={me} home={{ to: '/console', label: t('console.title') }} groups={[{ module: 'console', items }]}>
      {children}
    </AppShell>
  )
}

/** Écrans de la console ouverts à cette personne. */
function consoleScreens(me: Me) {
  const can = (code: string) => !!me.platform_permissions?.includes(code)
  const links: [string, string, boolean][] = [
    ['/console/organisations', 'console.organisations', can('platform_organisation.view')],
    ['/console/personnel', 'console.staff', can('platform_staff.manage')],
    ['/console/catalogue', 'console.catalogue', true],
    ['/console/parametres', 'console.settings', true],
    ['/console/audit', 'console.audit', can('platform_audit.view')],
  ]
  return links.filter(([, , shown]) => shown)
}

export function ConsoleHome({ me }: { me: Me }) {
  const { t } = useTranslation()
  return (
    <ConsolePage title={t('console.title')}>
      <ul className="divide-y">
        {consoleScreens(me).map(([to, label]) => (
          <li key={to}><Link to={to} className="underline">{t(label)}</Link></li>
        ))}
      </ul>
    </ConsolePage>
  )
}

/** E29 : liste des organisations ; création (workflow 10.1). */
export function ConsoleOrganisationsPage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const list = usePlatformQuery<OrganisationRow[]>('organisations')
  const [created, setCreated] = useState<string | null>(null)
  const create = usePlatformMutation<OrganisationRow, Record<string, string>>(
    (values) => ({
      path: 'organisations',
      body: {
        code: values.code,
        name: values.name,
        country: values.country,
        timezone: values.timezone,
        base_currency: values.base_currency,
        contact_name: values.contact_name,
        contact_email: values.contact_email,
        contact_phone: values.contact_phone,
        admin: { email: values.admin_email, first_name: values.admin_first_name, last_name: values.admin_last_name },
        modules: values.modules ? values.modules.split(',').map((m) => m.trim()).filter(Boolean) : [],
      },
    }),
    (organisation) => setCreated(organisation.name),
  )
  return (
    <ConsolePage title={t('console.organisations')} loading={list.isPending} error={list.error}>
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="py-2">
            <Link to={`/console/organisations/${row.id}`} className="underline">{row.name}</Link>
            <span className="block text-sm text-neutral-600">
              {row.code} · {t(`organisationStatus.${row.status}`)} ·{' '}
              {t('console.counts', { establishments: row.establishments, users: row.users })} ·{' '}
              {row.modules.join(', ') || '—'}
            </span>
          </li>
        ))}
      </ul>
      {me.platform_permissions?.includes('platform_organisation.manage') && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('console.newOrganisation')}</h2>
          {created && <p role="status">{t('console.created', { name: created })}</p>}
          <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('admin.create')}>
            <Field name="name" label={t('establishment.name')} required />
            <Field name="code" label={t('console.code')} required maxLength={20} />
            <Field name="country" label={t('console.country')} required maxLength={2} defaultValue="CD" />
            <Field name="timezone" label={t('establishment.timezone')} required defaultValue="Africa/Kinshasa" />
            <Field name="base_currency" label={t('establishment.currency')} required maxLength={3} defaultValue="USD" />
            <Field name="contact_name" label={t('console.contactName')} required />
            <Field name="contact_email" type="email" label={t('console.contactEmail')} required />
            <Field name="contact_phone" label={t('establishment.phone')} required />
            <Field name="admin_first_name" label={t('console.adminFirstName')} required />
            <Field name="admin_last_name" label={t('console.adminLastName')} required />
            <Field name="admin_email" type="email" label={t('console.adminEmail')} required />
            <Field name="modules" label={t('console.modules')} placeholder="pms, pos" />
          </Form>
        </section>
      )}
    </ConsolePage>
  )
}

/** E30 : fiche organisation cliente : statut, souscriptions, accès support. */
export function ConsoleOrganisationPage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const can = (code: string) => !!me.platform_permissions?.includes(code)
  const row = usePlatformQuery<OrganisationRow>(`organisations/${id}`)
  const subscriptions = usePlatformQuery<Subscription[]>(`organisations/${id}/subscriptions`)
  const status = usePlatformMutation<OrganisationRow, string>((action) => ({ path: `organisations/${id}/${action}` }))
  const save = usePlatformMutation<Subscription[], Subscription[]>((rows) => ({
    path: `organisations/${id}/subscriptions`,
    method: 'PUT',
    body: rows.map((r) => ({ module: r.module, starts_on: r.starts_on, ends_on: r.ends_on })),
  }))
  const support = usePlatformMutation<{ id: string }, Record<string, string>>((values) => ({
    path: `organisations/${id}/support-access`,
    body: { ...values, duration_hours: Number(values.duration_hours) },
  }))
  const data = row.data
  function toggle(module: string, on: boolean) {
    const today = new Date().toISOString().slice(0, 10)
    const current = (subscriptions.data ?? []).filter((s) => s.subscribed)
    const next = on
      ? [...current, { module, starts_on: today, ends_on: null } as Subscription]
      : current.filter((s) => s.module !== module)
    const question = on ? t('console.confirmOpen', { module }) : t('console.confirmClose', { module })
    if (window.confirm(question)) save.mutate(next)
  }

  const actions = data
    ? [
        { name: 'suspend', show: ['active', 'en_preparation'].includes(data.status) },
        { name: 'reactivate', show: data.status === 'suspendue' },
        { name: 'terminate', show: data.status !== 'resiliee' },
      ].filter((a) => a.show && can('platform_organisation.manage'))
    : []

  return (
    <ConsolePage title={data?.name ?? t('console.organisations')} back="/console/organisations"
      loading={row.isPending} error={row.error}>
      {data && (
        <>
          <p>{data.code} · <strong>{t(`organisationStatus.${data.status}`)}</strong> · {data.contact_name} ({data.contact_email})</p>
          <div className="flex flex-wrap gap-2">
            {actions.map(({ name }) => (
              <Button key={name} variant={name === 'terminate' ? 'danger' : 'secondary'}
                onClick={() => { if (window.confirm(t(`console.confirm.${name}`, { name: data.name }))) status.mutate(name) }}>
                {t(`console.actions.${name}`)}
              </Button>
            ))}
          </div>
          <ErrorMessage error={status.error} />
          <section className="space-y-1">
            <h2 className="text-lg font-medium">{t('console.subscriptions')}</h2>
            <ul>
              {subscriptions.data?.map((s) => (
                <li key={s.module}>
                  <label className="flex gap-2">
                    <input type="checkbox" checked={s.subscribed}
                      disabled={!can('platform_subscription.manage') || save.isPending}
                      onChange={(e) => toggle(s.module, e.target.checked)} />
                    {s.name}
                    {s.ends_on && <span className="text-sm text-neutral-600">({t('moduleState.until', { date: s.ends_on })})</span>}
                  </label>
                </li>
              ))}
            </ul>
            <ErrorMessage error={save.error} />
          </section>
          {can('platform_support.request') && (
            <section className="space-y-2">
              <h2 className="text-lg font-medium">{t('console.supportRequest')}</h2>
              {support.isSuccess && <p role="status">{t('console.supportSent')}</p>}
              <Form onSubmit={support.mutate} pending={support.isPending} error={support.error} submit={t('console.send')}>
                <Field name="reason" label={t('console.reason')} required />
                <Select name="level" label={t('console.level')} defaultValue="lecture">
                  <option value="lecture">{t('support.level.lecture')}</option>
                  <option value="ecriture">{t('support.level.ecriture')}</option>
                </Select>
                <Field name="duration_hours" type="number" min={1} max={24} defaultValue={4} label={t('console.hours')} required />
              </Form>
            </section>
          )}
        </>
      )}
    </ConsolePage>
  )
}

/** E32 : personnel Nodinno et ses droits. */
export function ConsoleStaffPage() {
  const { t } = useTranslation()
  const staff = usePlatformQuery<Staff[]>('staff')
  const codes = usePlatformQuery<PlatformPermission[]>('permissions')
  const [password, setPassword] = useState<string | null>(null)
  const [chosen, setChosen] = useState<string[]>([])
  const create = usePlatformMutation<{ provisional_password: string }, Record<string, string>>(
    (values) => ({ path: 'staff', body: { ...values, permissions: chosen } }),
    (result) => setPassword(result.provisional_password),
  )
  const update = usePlatformMutation<Staff[], { id: string; permissions: string[] }>(({ id, permissions }) => ({
    path: `staff/${id}`, method: 'PATCH', body: { permissions },
  }))
  return (
    <ConsolePage title={t('console.staff')} loading={staff.isPending} error={staff.error}>
      <ul className="divide-y">
        {staff.data?.map((person) => (
          <li key={person.id} className="space-y-1 py-2">
            <p>{person.first_name} {person.last_name} · {person.email}</p>
            <div className="flex flex-wrap gap-3 text-sm">
              {codes.data?.map((code) => (
                <label key={code.code} className="flex gap-1">
                  <input type="checkbox" checked={person.permissions.includes(code.code)}
                    onChange={(e) => update.mutate({
                      id: person.id,
                      permissions: e.target.checked
                        ? [...person.permissions, code.code]
                        : person.permissions.filter((c) => c !== code.code),
                    })} />
                  {code.label}
                </label>
              ))}
            </div>
          </li>
        ))}
      </ul>
      <ErrorMessage error={update.error} />
      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('console.newStaff')}</h2>
        {password && <p role="status">{t('admin.newProvisional')} <span className="font-mono">{password}</span></p>}
        <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('admin.create')}>
          <Field name="first_name" label={t('profile.firstName')} required />
          <Field name="last_name" label={t('profile.lastName')} required />
          <Field name="email" type="email" label={t('login.email')} required />
          <fieldset className="space-y-1">
            <legend className="text-sm font-medium">{t('console.rights')}</legend>
            {codes.data?.map((code) => (
              <label key={code.code} className="flex gap-2">
                <input type="checkbox" checked={chosen.includes(code.code)}
                  onChange={(e) => setChosen(e.target.checked ? [...chosen, code.code] : chosen.filter((c) => c !== code.code))} />
                {code.label}
              </label>
            ))}
          </fieldset>
        </Form>
      </section>
    </ConsolePage>
  )
}

/** E31 : catalogue des modules, lecture seule. */
export function ConsoleCataloguePage() {
  const { t } = useTranslation()
  const list = usePlatformQuery<CatalogueModule[]>('modules')
  return (
    <ConsolePage title={t('console.catalogue')} loading={list.isPending} error={list.error}>
      <ul className="divide-y text-sm">
        {list.data?.map((m) => (
          <li key={m.code} className="py-2">
            <strong>{m.name}</strong> ({m.code} {m.version}, {m.status})
            {m.requires.length > 0 && ` · ${t('moduleState.requires', { list: m.requires.join(', ') })}`}
            <span className="block text-neutral-600">{m.permissions.join(', ') || '—'}</span>
          </li>
        ))}
      </ul>
    </ConsolePage>
  )
}

/** E33 : valeurs par défaut de la plateforme et verrous. */
export function ConsoleSettingsPage({ me }: { me: Me }) {
  const { t } = useTranslation()
  const rows = usePlatformQuery<Setting[]>('settings')
  const save = usePlatformMutation<Setting[], { values: Record<string, unknown>; locks: Record<string, boolean> }>(
    (change) => ({ path: 'settings', method: 'PATCH', body: change }),
  )
  const editable = !!me.platform_permissions?.includes('platform_setting.manage')
  return (
    <ConsolePage title={t('console.settings')} loading={rows.isPending} error={rows.error}>
      {rows.data && (
        <SettingsForm key={rows.dataUpdatedAt} rows={rows.data} canEdit={editable} canLock={editable}
          pending={save.isPending} error={save.error} onSave={save.mutate} />
      )}
      {save.isSuccess && <p role="status">{t('settings.saved')}</p>}
    </ConsolePage>
  )
}

/** E34 (partie audit) : actions du personnel. */
export function ConsoleAuditPage() {
  const { t } = useTranslation()
  const rows = usePlatformQuery<{ results: AuditRow[] }>('audit-logs')
  return (
    <ConsolePage title={t('console.audit')} loading={rows.isPending} error={rows.error}>
      {rows.data?.results.length === 0 && <p>{t('journal.none')}</p>}
      <ul className="divide-y text-sm">
        {rows.data?.results.map((row) => (
          <li key={row.id} className="py-1">
            <code>{row.action}</code> · {new Date(row.created_at).toLocaleString()}
            <span className="block text-neutral-600">{JSON.stringify(row.after)}</span>
          </li>
        ))}
      </ul>
    </ConsolePage>
  )
}

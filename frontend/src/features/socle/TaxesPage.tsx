import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type Tax = components['schemas']['Tax']
type Family = components['schemas']['Family']
type Calculation = components['schemas']['Calculation']

/** E43 : taxes, taux datés, portée et simulateur de calcul (spécifications 4.1). */
export function TaxesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const list = useHereQuery<Tax[]>('socle/taxes')
  const families = useHereQuery<Family[]>('socle/sales-families')
  const profile = useOrgMutation<unknown, void>(() => ({ path: 'socle/country-profile', here: true }))

  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.taxes')}>
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  const familyName = (code: string) => families.data?.find((f) => f.code === code)?.name ?? code
  return (
    <AdminPage title={t('menu.socle.taxes')} loading={list.isPending} error={list.error}>
      {list.data?.length === 0 && (
        <div className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{t('taxes.empty')}</p>
          <Button disabled={profile.isPending} onClick={() => profile.mutate()}>
            {t('taxes.loadProfile')}
          </Button>
          <ErrorMessage error={profile.error} />
        </div>
      )}
      <ul className="divide-y">
        {list.data?.map((tax) => (
          <TaxRow key={tax.id} tax={tax} familyName={familyName} />
        ))}
      </ul>
      {families.data && <NewTax families={families.data} />}
      {families.data && <Families families={families.data} />}
      {families.data && <Simulator families={families.data} />}
    </AdminPage>
  )
}

function TaxRow({ tax, familyName }: { tax: Tax; familyName: (code: string) => string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const base = `socle/taxes/${tax.id}`
  const rate = useOrgMutation<Tax, Record<string, string>>((values) => ({
    path: `${base}/rates`,
    body: values,
    here: true,
  }))
  const close = useOrgMutation<Tax, Record<string, string>>((values) => ({
    path: `${base}/close`,
    body: values,
    here: true,
  }))
  const unit = tax.kind === 'pourcentage' ? '%' : (tax.rates[0]?.currency ?? '')
  return (
    <li className="space-y-2 py-2">
      <button type="button" className="text-left" onClick={() => setOpen(!open)}>
        <strong>{tax.name}</strong> ({tax.code}) ·{' '}
        {tax.current !== null ? `${Number(tax.current)} ${unit}` : t('taxes.noCurrent')} ·{' '}
        {t(`taxes.modes.${tax.mode}`)}
        {tax.compound && ` · ${t('taxes.compound')}`}
        {tax.closed_on && ` · ${t('taxes.closedOn', { date: tax.closed_on })}`}
        <span className="block text-sm text-neutral-600">
          {tax.families.length ? tax.families.map(familyName).join(', ') : t('taxes.allFamilies')} ·{' '}
          {tax.establishment_ids.length ? t('taxes.someEstablishments', { count: tax.establishment_ids.length }) : t('taxes.allEstablishments')}
        </span>
      </button>
      {open && (
        <div className="space-y-3 border-l-2 border-neutral-300 pl-3">
          <table className="text-sm">
            <tbody>
              {tax.rates.map((r) => (
                <tr key={r.valid_from}>
                  <td className="pr-3">{Number(r.value)} {unit}</td>
                  <td>{t('taxes.period', { from: r.valid_from, to: r.valid_to ?? '…' })}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!tax.closed_on && (
            <>
              <Form onSubmit={rate.mutate} pending={rate.isPending} error={rate.error} submit={t('taxes.newRate')}>
                <Field name="value" type="number" step="0.0001" min={0} label={t('taxes.value')} required />
                {tax.kind === 'montant_fixe' && <Field name="currency" label={t('establishment.currency')} maxLength={3} required />}
                <Field name="valid_from" type="date" label={t('taxes.from')} required />
              </Form>
              <Form
                onSubmit={(values) => {
                  if (window.confirm(t('taxes.confirmClose', { name: tax.name }))) close.mutate(values)
                }}
                pending={close.isPending}
                error={close.error}
                submit={t('taxes.close')}
              >
                <Field name="on" type="date" label={t('taxes.closeOn')} required />
              </Form>
            </>
          )}
        </div>
      )}
    </li>
  )
}

function NewTax({ families }: { families: Family[] }) {
  const { t } = useTranslation()
  const [kind, setKind] = useState('pourcentage')
  const [chosen, setChosen] = useState<string[]>([])
  const create = useOrgMutation<Tax, Record<string, string>>((values) => ({
    path: 'socle/taxes',
    body: {
      ...values,
      kind,
      sequence: Number(values.sequence || 10),
      compound: values.compound === 'on',
      families: chosen,
    },
    here: true,
  }))
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('taxes.new')}</h2>
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('admin.create')}>
        <Field name="code" label={t('taxes.code')} required maxLength={40} placeholder="SEJOUR" />
        <Field name="name" label={t('establishment.name')} required placeholder={t('taxes.namePlaceholder')} />
        <Select label={t('taxes.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="pourcentage">{t('taxes.kinds.pourcentage')}</option>
          <option value="montant_fixe">{t('taxes.kinds.montant_fixe')}</option>
        </Select>
        <Select name="mode" label={t('taxes.mode')} defaultValue="ajoutee">
          <option value="ajoutee">{t('taxes.modes.ajoutee')}</option>
          <option value="incluse">{t('taxes.modes.incluse')}</option>
        </Select>
        <Field name="value" type="number" step="0.0001" min={0}
          label={kind === 'pourcentage' ? t('taxes.percent') : t('taxes.amountPerUnit')} required />
        {kind === 'montant_fixe' && <Field name="currency" label={t('establishment.currency')} maxLength={3} required placeholder="USD" />}
        <Field name="valid_from" type="date" label={t('taxes.from')} />
        <Field name="sequence" type="number" min={0} label={t('taxes.sequence')} placeholder="10" />
        <label className="flex gap-2"><input type="checkbox" name="compound" /> {t('taxes.compoundHelp')}</label>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">{t('taxes.families')}</legend>
          {families.map((family) => (
            <label key={family.code} className="mr-3 inline-flex gap-1">
              <input type="checkbox" checked={chosen.includes(family.code)}
                onChange={(e) => setChosen(e.target.checked ? [...chosen, family.code] : chosen.filter((c) => c !== family.code))} />
              {family.name}
            </label>
          ))}
          <p className="text-sm text-neutral-600">{t('taxes.familiesHelp')}</p>
        </fieldset>
      </Form>
    </section>
  )
}

function Families({ families }: { families: Family[] }) {
  const { t } = useTranslation()
  const add = useOrgMutation<Family, Record<string, string>>((values) => ({
    path: 'socle/sales-families',
    body: values,
    here: true,
  }))
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('taxes.familiesTitle')}</h2>
      <p className="text-sm">{families.map((f) => `${f.name} (${f.code})`).join(' · ') || '—'}</p>
      <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('taxes.addFamily')}>
        <Field name="code" label={t('taxes.code')} required maxLength={40} />
        <Field name="name" label={t('establishment.name')} required />
      </Form>
    </section>
  )
}

/** Simulation d'une ligne, avec les taxes réellement applicables dans l'établissement. */
function Simulator({ families }: { families: Family[] }) {
  const { t } = useTranslation()
  const simulate = useOrgMutation<Calculation, Record<string, string>>((values) => ({
    path: 'socle/taxes/calculate',
    body: {
      currency: values.currency,
      on_date: values.on_date || undefined,
      lines: [{ quantity: values.quantity, unit_price: values.unit_price, family: values.family }],
    },
    here: true,
  }))
  const result = simulate.data
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('taxes.simulator')}</h2>
      <Form onSubmit={simulate.mutate} pending={simulate.isPending} error={simulate.error} submit={t('taxes.simulate')}>
        <Select name="family" label={t('taxes.family')} defaultValue={families[0]?.code ?? ''}>
          {families.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
        </Select>
        <Field name="quantity" type="number" step="0.01" min={0.01} defaultValue={1} label={t('taxes.quantity')} required />
        <Field name="unit_price" type="number" step="0.01" min={0} label={t('taxes.unitPrice')} required />
        <Field name="currency" label={t('establishment.currency')} defaultValue="USD" maxLength={3} required />
        <Field name="on_date" type="date" label={t('taxes.onDate')} />
      </Form>
      {result && (
        <table role="status" className="text-sm">
          <tbody>
            <tr><td className="pr-4">{t('taxes.totalHt')}</td><td>{result.total_ht} {result.currency}</td></tr>
            {result.lines[0].taxes.map((tax) => (
              <tr key={tax.code}>
                <td className="pr-4">{tax.name} ({t(`taxes.modes.${tax.mode}`)})</td>
                <td>{tax.amount} {result.currency}</td>
              </tr>
            ))}
            <tr className="font-medium"><td className="pr-4">{t('taxes.total')}</td><td>{result.total} {result.currency}</td></tr>
          </tbody>
        </table>
      )}
    </section>
  )
}

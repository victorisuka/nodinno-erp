import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type Currency = components['schemas']['Currency']
type Rate = components['schemas']['Rate']
type Conversion = components['schemas']['Conversion']

/** E44 : devises, règle d'arrondi, taux de change datés et conversion (spécifications 4.2). */
export function CurrenciesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const currencies = useHereQuery<Currency[]>('socle/currencies')
  const rates = useHereQuery<Rate[]>('socle/exchange-rates')
  const addRate = useOrgMutation<Rate, Record<string, string>>((values) => ({
    path: 'socle/exchange-rates',
    body: { ...values, valid_at: values.valid_at ? new Date(values.valid_at).toISOString() : undefined },
    here: true,
  }))
  const addCurrency = useOrgMutation<Currency, Record<string, string>>((values) => ({
    path: 'socle/currencies',
    body: { ...values, decimals: Number(values.decimals || 2) },
    here: true,
  }))
  const convert = useOrgMutation<Conversion, Record<string, string>>((values) => ({
    path: 'socle/conversions',
    body: values,
    here: true,
  }))

  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.currencies')}>
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  const codes = currencies.data?.map((c) => c.code) ?? []
  return (
    <AdminPage title={t('menu.socle.currencies')} loading={currencies.isPending} error={currencies.error}>
      {currencies.data?.length === 0 && <p>{t('currencies.empty')}</p>}
      <ul className="divide-y">
        {currencies.data?.map((c) => (
          <li key={c.id} className="py-2">
            <strong>{c.code}</strong> · {c.name} {c.symbol && `(${c.symbol})`}
            <span className="block text-sm text-neutral-600">
              {t('currencies.decimals', { count: c.decimals })} · {t(`currencies.rounding.${c.rounding}`)}
              {c.cash_increment && ` · ${t('currencies.cashStep', { step: Number(c.cash_increment) })}`}
              {c.locked && ` · ${t('currencies.locked')}`}
            </span>
          </li>
        ))}
      </ul>

      {codes.length >= 2 && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('currencies.rates')}</h2>
          <Form onSubmit={addRate.mutate} pending={addRate.isPending} error={addRate.error} submit={t('currencies.addRate')}>
            <Select name="source" label={t('currencies.source')} defaultValue={codes.includes('USD') ? 'USD' : codes[0]}>
              {codes.map((code) => <option key={code} value={code}>{code}</option>)}
            </Select>
            <Select name="target" label={t('currencies.target')} defaultValue={codes.includes('CDF') ? 'CDF' : codes[1]}>
              {codes.map((code) => <option key={code} value={code}>{code}</option>)}
            </Select>
            <Field name="rate" type="number" step="0.00000001" min={0} label={t('currencies.rate')} required placeholder="2850" />
            <Field name="valid_at" type="datetime-local" label={t('currencies.validAt')} />
          </Form>
          {rates.data?.length === 0 && <p>{t('currencies.noRate')}</p>}
          <table className="text-sm">
            <tbody>
              {rates.data?.slice(0, 20).map((r) => (
                <tr key={r.id}>
                  <td className="pr-3">1 {r.source} = {Number(r.rate)} {r.target}</td>
                  <td className="text-neutral-600">{new Date(r.valid_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h3 className="font-medium">{t('currencies.converter')}</h3>
          <Form onSubmit={convert.mutate} pending={convert.isPending} error={convert.error} submit={t('currencies.convert')}>
            <Field name="amount" type="number" step="0.01" min={0} label={t('currencies.amount')} required />
            <Select name="source" label={t('currencies.source')} defaultValue={codes[0]}>
              {codes.map((code) => <option key={code} value={code}>{code}</option>)}
            </Select>
            <Select name="target" label={t('currencies.target')} defaultValue={codes[1]}>
              {codes.map((code) => <option key={code} value={code}>{code}</option>)}
            </Select>
          </Form>
          {convert.data && (
            <p role="status">
              {convert.data.amount} {convert.data.currency} · {t('currencies.appliedRate', { rate: Number(convert.data.rate) })}
            </p>
          )}
        </section>
      )}

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('currencies.new')}</h2>
        <Form onSubmit={addCurrency.mutate} pending={addCurrency.isPending} error={addCurrency.error} submit={t('admin.create')}>
          <Field name="code" label={t('currencies.code')} required maxLength={3} placeholder="EUR" />
          <Field name="name" label={t('establishment.name')} required />
          <Field name="symbol" label={t('currencies.symbol')} maxLength={8} />
          <Field name="decimals" type="number" min={0} max={4} defaultValue={2} label={t('currencies.decimalsLabel')} />
          <Select name="rounding" label={t('currencies.roundingLabel')} defaultValue="demi_superieur">
            {['demi_superieur', 'bancaire', 'inferieur'].map((r) => <option key={r} value={r}>{t(`currencies.rounding.${r}`)}</option>)}
          </Select>
        </Form>
      </section>
    </AdminPage>
  )
}

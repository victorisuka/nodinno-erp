import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { ApiError, request } from '@/api/client'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, LanguageSelect, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { ConsentPanel } from '@/features/crm/ConsentPanel'
import { GuestSummary } from '@/features/crm/GuestSummary'
import { LoyaltyCard } from '@/features/crm/LoyaltyCard'
import { KnowledgePanel } from '@/features/crm/KnowledgePanel'
import { HealthNotes } from '@/features/pms/HealthNotes'
import { amount, openPdf } from './billing'

type Customer = components['schemas']['Customer']
type Contact = Customer['contacts'][number]
type Address = Customer['addresses'][number]
type Sensitive = components['schemas']['Sensitive']

/** E41 : fiche client. Les données sensibles restent masquées tant qu'on ne les demande pas. */
export function CustomerPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const customer = useHereQuery<Customer>(`socle/customers/${id}`)
  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.socle.customers')} back="/clients">
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  return (
    <AdminPage
      title={customer.data?.name ?? t('menu.socle.customers')}
      back="/clients"
      loading={customer.isPending}
      error={customer.error}
    >
      {customer.data && <Sheet key={customer.data.version} customer={customer.data} />}
    </AdminPage>
  )
}

function Sheet({ customer }: { customer: Customer }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const locked = ['fusionne', 'anonymise'].includes(customer.status ?? '')
  const editable = canHere('customer.edit') && !locked
  const [contacts, setContacts] = useState<Contact[]>(customer.contacts)
  const [addresses, setAddresses] = useState<Address[]>(customer.addresses)
  const path = `socle/customers/${customer.id}`
  const save = useOrgMutation<Customer, Record<string, unknown>>((changes) => ({
    path,
    method: 'PATCH',
    body: { ...changes, version: customer.version },
    here: true,
  }))
  const action = useOrgMutation<Customer, string>((name) => ({ path: `${path}/${name}`, here: true }))

  function saveIdentity(values: Record<string, string>) {
    save.mutate({
      ...values,
      payment_days: values.payment_days ? Number(values.payment_days) : null,
      credit_limit: values.credit_limit || null,
    })
  }

  return (
    <div className="space-y-6">
      <p>
        {customer.number} · {t(`customers.kinds.${customer.kind}`)} ·{' '}
        <strong>{t(`customers.statuses.${customer.status}`)}</strong>
        {customer.is_walk_in && ` · ${t('customers.walkIn')}`}
        {customer.company_name_linked && ` · ${t('customers.employeeOf', { name: customer.company_name_linked })}`}
      </p>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('customers.identity')}</h2>
        <fieldset disabled={!editable}>
          <Form onSubmit={saveIdentity} pending={save.isPending} error={save.error} submit={t('profile.save')}>
            {customer.kind === 'societe' ? (
              <Field name="company_name" label={t('customers.companyName')} defaultValue={customer.company_name} required />
            ) : (
              <>
                <Field name="first_name" label={t('profile.firstName')} defaultValue={customer.first_name} />
                <Field name="last_name" label={t('profile.lastName')} defaultValue={customer.last_name} />
              </>
            )}
            <Select name="category" label={t('customers.category')} defaultValue={customer.category}>
              {['individuel', 'societe', 'agence', 'institution'].map((c) => (
                <option key={c} value={c}>{t(`customers.categories.${c}`)}</option>
              ))}
            </Select>
            <LanguageSelect name="language" label={t('customers.language')} inherit={t('customers.hotelLanguage')} defaultValue={customer.language} />
            <Field name="currency" label={t('establishment.currency')} defaultValue={customer.currency} maxLength={3} />
            {!customer.is_walk_in && (
              <>
                <Field name="credit_limit" type="number" min={0} label={t('customers.creditLimit')}
                  defaultValue={customer.credit_limit ?? ''} />
                <Field name="payment_days" type="number" min={0} max={365} label={t('customers.paymentDays')}
                  defaultValue={customer.payment_days ?? ''} />
              </>
            )}
            <Field name="notes" label={t('customers.notes')} defaultValue={customer.notes} />
          </Form>
        </fieldset>
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('customers.contacts')}</h2>
        {contacts.length === 0 && <p>{t('customers.noContact')}</p>}
        <ul className="space-y-1">
          {contacts.map((contact, index) => (
            <li key={`${contact.channel}-${index}`} className="flex items-center gap-2">
              <span className="w-24 text-sm">{t(`customers.channels.${contact.channel}`)}</span>
              <input
                aria-label={t(`customers.channels.${contact.channel}`)}
                disabled={!editable}
                value={contact.value}
                onChange={(e) => setContacts(contacts.map((c, i) => (i === index ? { ...c, value: e.target.value } : c)))}
                className="grow rounded border border-neutral-400 px-2 py-1"
              />
              {editable && (
                <button type="button" className="underline" onClick={() => setContacts(contacts.filter((_, i) => i !== index))}>
                  {t('admin.remove')}
                </button>
              )}
            </li>
          ))}
        </ul>
        {editable && (
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setContacts([...contacts, { channel: 'telephone', value: '', is_primary: false }])}>
              {t('customers.addPhone')}
            </Button>
            <Button onClick={() => setContacts([...contacts, { channel: 'email', value: '', is_primary: false }])}>
              {t('customers.addEmail')}
            </Button>
            <Button onClick={() => save.mutate({ contacts: contacts.filter((c) => c.value.trim()) })}>
              {t('profile.save')}
            </Button>
          </div>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('customers.addresses')}</h2>
        {addresses.length === 0 && <p>{t('customers.noAddress')}</p>}
        <ul className="divide-y text-sm">
          {addresses.map((address, index) => (
            <li key={index} className="flex justify-between gap-2 py-1">
              <span>
                {t(`customers.addressKinds.${address.kind}`)} · {address.lines}
                {address.city && `, ${address.city}`} {address.country}
              </span>
              {editable && (
                <button type="button" className="underline" onClick={() => setAddresses(addresses.filter((_, i) => i !== index))}>
                  {t('admin.remove')}
                </button>
              )}
            </li>
          ))}
        </ul>
        {editable && (
          <Form
            onSubmit={(values) => {
              const next = [...addresses, values as unknown as Address]
              setAddresses(next)
              save.mutate({ addresses: next })
            }}
            pending={save.isPending}
            error={null}
            submit={t('customers.addAddress')}
          >
            <Select name="kind" label={t('customers.addressKind')} defaultValue="facturation">
              {['facturation', 'domicile', 'livraison'].map((k) => (
                <option key={k} value={k}>{t(`customers.addressKinds.${k}`)}</option>
              ))}
            </Select>
            <Field name="lines" label={t('establishment.address')} required />
            <Field name="city" label={t('customers.city')} />
            <Field name="country" label={t('console.country')} maxLength={2} placeholder="CD" />
          </Form>
        )}
      </section>

      {canHere('customer.sensitive') && !customer.is_walk_in && !locked && <SensitivePart customer={customer} />}
      {customer.kind === 'personne' && !customer.is_walk_in && !locked && <HealthNotes customerId={customer.id} />}

      {!customer.is_walk_in && !locked && <><GuestSummary customerId={customer.id} /><LoyaltyCard customerId={customer.id} /><KnowledgePanel customerId={customer.id} person={customer.kind === 'personne'} /><ConsentPanel customerId={customer.id} /></>}

      <CustomerAccount customer={customer} />

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('establishment.lifecycle')}</h2>
        <div className="flex flex-wrap gap-2">
          {editable && !customer.is_walk_in && customer.status === 'actif' && (
            <Button onClick={() => { if (window.confirm(t('customers.confirmArchive', { name: customer.name }))) action.mutate('archive') }}>
              {t('customers.archive')}
            </Button>
          )}
          {editable && customer.status === 'archive' && (
            <Button onClick={() => action.mutate('reactivate')}>{t('customers.reactivate')}</Button>
          )}
          {canHere('customer.anonymise') && !customer.is_walk_in && !locked && (
            <Button
              variant="danger"
              onClick={() => { if (window.confirm(t('customers.confirmAnonymise', { name: customer.name }))) action.mutate('anonymise') }}
            >
              {t('customers.anonymise')}
            </Button>
          )}
        </div>
        <ErrorMessage error={action.error} />
      </section>
    </div>
  )
}

/** Lecture à la demande : chaque affichage est inscrit au journal d'audit (EF-SOC-03). */
function SensitivePart({ customer }: { customer: Customer }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [data, setData] = useState<Sensitive | null>(null)
  const [error, setError] = useState<unknown>(null)
  const path = `socle/customers/${customer.id}/sensitive`
  const save = useOrgMutation<Sensitive, Record<string, unknown>>(
    (body) => ({ path, method: 'PUT', body, here: true }),
    (result) => setData(result),
  )
  const duplicate = save.error instanceof ApiError && save.error.code === 'DOUBLON_PROBABLE'

  async function reveal() {
    setError(null)
    try {
      setData(await request<Sensitive>(path, { organisationId, establishmentId }))
    } catch (failure) {
      setError(failure)
    }
  }

  function submit(values: Record<string, string>) {
    const documents = values.doc_number
      ? [{ doc_type: values.doc_type, number: values.doc_number, valid_until: values.valid_until || null, country: values.doc_country }]
      : (data?.documents ?? []).map(({ doc_type, number, valid_until, country }) => ({ doc_type, number, valid_until, country }))
    save.mutate({ birth_date: values.birth_date || null, nationality: values.nationality, documents, force: duplicate })
  }

  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('customers.sensitive')}</h2>
      {!data ? (
        <>
          <p className="text-sm text-neutral-600">{t(customer.has_sensitive ? 'customers.sensitiveHidden' : 'customers.sensitiveEmpty')}</p>
          <Button onClick={() => void reveal()}>{t('customers.reveal')}</Button>
          <ErrorMessage error={error} />
        </>
      ) : (
        <>
          {data.documents.map((doc) => (
            <p key={doc.number} className="text-sm">
              {doc.doc_type} · <span className="font-mono">{doc.number}</span>
              {doc.valid_until && ` · ${t('customers.validUntil', { date: doc.valid_until })}`} {doc.country}
            </p>
          ))}
          {duplicate && <p role="alert" className="text-amber-700">{t('customers.duplicateDocument')}</p>}
          <Form onSubmit={submit} pending={save.isPending} error={duplicate ? null : save.error}
            submit={duplicate ? t('customers.saveAnyway') : t('profile.save')}>
            <Field name="birth_date" type="date" label={t('customers.birthDate')} defaultValue={data.birth_date ?? ''} />
            <Field name="nationality" label={t('customers.nationality')} maxLength={2} defaultValue={data.nationality} />
            <Field name="doc_type" label={t('customers.docType')} placeholder={t('customers.docTypeHint')} />
            <Field name="doc_number" label={t('customers.docNumber')} />
            <Field name="valid_until" type="date" label={t('customers.validUntilLabel')} />
            <Field name="doc_country" label={t('console.country')} maxLength={2} />
          </Form>
        </>
      )}
    </section>
  )
}

/** E51 Compte client : crédits, factures dues, solde net par devise, relevé. */
function CustomerAccount({ customer }: { customer: Customer }) {
  const { t } = useTranslation()
  const [showStatement, setShowStatement] = useState(false)
  const account = useHereQuery<components['schemas']['Account']>(`socle/customers/${customer.id}/account`)
  const data = account.data
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{t('account.title')}</h2>
      {data && data.totals.length === 0 && <p className="text-sm">{t('account.empty')}</p>}
      {data?.totals.map((total) => (
        <p key={total.currency}>
          {t('account.totals', { due: amount(total.due, total.currency), credit: amount(total.credit, total.currency) })}{' '}
          · <strong>{Number(total.net) > 0
            ? t('account.owes', { value: amount(total.net, total.currency) })
            : Number(total.net) < 0
              ? t('account.hasCredit', { value: amount(-Number(total.net), total.currency) })
              : t('account.balanced')}</strong>
        </p>
      ))}
      {data && data.invoices.length > 0 && (
        <ul className="text-sm">
          {data.invoices.map((i) => (
            <li key={i.invoice_id}>
              <Link className="underline" to={`/factures/${i.invoice_id}`}>{i.number}</Link>
              {' '}· {t('payments.due', { value: amount(i.balance_due, i.currency) })}
              {i.due_date && ` · ${t('invoices.dueOn', { date: i.due_date })}`}
            </li>
          ))}
        </ul>
      )}
      {data && data.credits.length > 0 && (
        <ul className="text-sm">
          {data.credits.map((c) => (
            <li key={c.payment_id}>
              <Link className="underline" to={`/encaissements/${c.payment_id}`}>{c.number}</Link>
              {' '}· {t('payments.available', { value: amount(c.available, c.currency) })}
            </li>
          ))}
        </ul>
      )}
      {!customer.is_walk_in && (
        <Button onClick={() => setShowStatement(!showStatement)}>{t(showStatement ? 'account.hideStatement' : 'account.statement')}</Button>
      )}
      {showStatement && <Statement customer={customer} />}
    </section>
  )
}

/** Relevé d'une période, par devise, et sa version PDF à remettre au client (décision 0038). */
function Statement({ customer }: { customer: Customer }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const [start, setStart] = useState(() => `${new Date().getFullYear()}-01-01`)
  const [end, setEnd] = useState('')
  const [language, setLanguage] = useState('')
  const [pdfError, setPdfError] = useState<unknown>(null)
  const query = new URLSearchParams({ ...(start && { from: start }), ...(end && { to: end }) })
  const path = `socle/customers/${customer.id}/statement`
  const statement = useHereQuery<components['schemas']['Statement'][]>(`${path}?${query}`)
  const openStatement = () => {
    setPdfError(null)
    openPdf(`${path}/pdf?${new URLSearchParams([...query, ['language', language]])}`, { organisationId, establishmentId }).catch(setPdfError)
  }
  const money = (value: string, currency: string) => (Number(value) ? amount(value, currency) : '')
  return (
    <div className="space-y-3">
      <div className="form-grid">
        <Field type="date" label={t('account.from')} value={start} onChange={(e) => setStart(e.target.value)} />
        <Field type="date" label={t('account.to')} value={end} onChange={(e) => setEnd(e.target.value)} />
        <LanguageSelect label={t('account.language')} inherit={t('preRegistration.customerLanguage')} value={language} onChange={(e) => setLanguage(e.target.value)} />
        <Button onClick={openStatement}>{t('account.pdf')}</Button>
      </div>
      <ErrorMessage error={statement.error ?? pdfError} />
      {statement.data?.length === 0 && <p className="text-sm">{t('account.noMovement')}</p>}
      {statement.data?.map((account) => (
        <div key={account.currency} className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="py-1 text-left font-medium">{t('account.in', { currency: account.currency })}</caption>
            <thead>
              <tr className="text-left">
                <th>{t('account.date')}</th><th>{t('account.operation')}</th><th>{t('account.reference')}</th>
                <th>{t('account.debit')}</th><th>{t('account.credit')}</th><th>{t('account.balance')}</th>
              </tr>
            </thead>
            <tbody>
              {start && (
                <tr className="border-t">
                  <td /><td colSpan={4}>{t('account.opening')}</td><td>{amount(account.opening, account.currency)}</td>
                </tr>
              )}
              {account.lines.map((line, index) => (
                <tr key={index} className="border-t">
                  <td>{showDates(line.date)}</td><td>{t(`account.kinds.${line.kind}`)}</td><td>{line.reference}</td>
                  <td>{money(line.debit, account.currency)}</td><td>{money(line.credit, account.currency)}</td>
                  <td>{amount(line.balance, account.currency)}</td>
                </tr>
              ))}
              <tr className="border-t font-medium">
                <td /><td colSpan={2}>{t('account.total')}</td><td>{amount(account.debit, account.currency)}</td>
                <td>{amount(account.credit, account.currency)}</td><td>{amount(account.closing, account.currency)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      ))}
      {canHere('reminder.send') && customer.status !== 'anonymise' && (
        <StatementSendings customer={customer} start={start} end={end} language={language} empty={!statement.data?.length} />
      )}
    </div>
  )
}

/** Envoi du relevé affiché, et ses envois passés. */
function StatementSendings({ customer, start, end, language, empty }: { customer: Customer; start: string; end: string; language: string; empty: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const path = `socle/customers/${customer.id}/statement/sendings`
  const sendings = useHereQuery<components['schemas']['StatementSending'][]>(path)
  const emails = customer.contacts.filter((c) => c.channel === 'email')
  const [email, setEmail] = useState((emails.find((c) => c.is_primary) ?? emails[0])?.value ?? '')
  const [message, setMessage] = useState('')
  const [pdfError, setPdfError] = useState<unknown>(null)
  const send = useOrgMutation<unknown, { again: boolean; target: string }>(
    ({ again }) => ({ path, here: true, body: { start: start || null, end: end || null, language, email, message, again } }),
    () => setMessage(''),
  )
  // Déjà parti aujourd'hui : le même bouton demande de confirmer, pour ce relevé et cette adresse.
  const target = [start, end, email].join()
  const twice = send.variables?.target === target && send.error instanceof ApiError && send.error.code === 'DEJA_ENVOYE'
  return (
    <>
      <form hidden={empty} className="space-y-3" onSubmit={(e) => { e.preventDefault(); send.mutate({ again: twice, target }) }}>
        <h3 className="font-medium">{t('account.send.title')}</h3>
        <Field type="email" required label={t('account.send.email')} value={email} onChange={(e) => setEmail(e.target.value)} />
        <label className="block space-y-1 text-sm font-medium">
          {t('account.send.message')}
          <textarea className="w-full rounded border border-neutral-300 bg-white p-2 font-normal" rows={2} maxLength={1000} value={message} onChange={(e) => setMessage(e.target.value)} />
        </label>
        <Button type="submit" disabled={send.isPending}>{t(twice ? 'account.send.again' : 'account.send.submit')}</Button>
        <ErrorMessage error={send.error ?? sendings.error ?? pdfError} />
      </form>
      {sendings.data && sendings.data.length > 0 && (
        <ul className="text-sm" aria-label={t('account.send.history')}>
          {sendings.data.map((s) => (
            <li key={s.id}>
              <button type="button" className="underline" onClick={() => {
                setPdfError(null)
                openPdf(`socle/statement-sendings/${s.id}/pdf`, { organisationId, establishmentId }).catch(setPdfError)
              }}>{t('account.send.on', { date: showDates(s.day) })}</button>
              {' '}· {s.start ? t('account.send.period', { start: showDates(s.start), end: showDates(s.end) }) : t('account.send.until', { end: showDates(s.end) })}
              {' '}· {s.email} · {t(`account.send.statuses.${s.status}`)}
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

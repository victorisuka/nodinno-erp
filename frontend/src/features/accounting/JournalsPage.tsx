import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { JOURNAL_TYPES, TREASURY, postable, useAccounts, type Journal } from './model'
import { LedgerFrame } from './shared'

/** E153 : journaux du dossier (Comptabilité, 4.3). */
export function JournalsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const journals = useHereQuery<Journal[]>('accounting/journals')
  const [creating, setCreating] = useState(false)
  return (
    <LedgerFrame title={t('menu.accounting.journals')} help={t('accounting.journal.help')} loading={journals.isPending} error={journals.error}
      actions={canHere('journal.manage') && !creating && <Button variant="primary" onClick={() => setCreating(true)}>{t('accounting.journal.new')}</Button>}>
      {() => (
        <>
          {creating && (
            <section>
              <CardTitle action={<Button onClick={() => setCreating(false)}>{t('common.cancel')}</Button>}>{t('accounting.journal.new')}</CardTitle>
              <CreateForm used={(journals.data ?? []).filter((j) => j.status === 'actif').map((j) => j.account_id)} onDone={() => setCreating(false)} />
            </section>
          )}
          <ul className="divide-y">{journals.data?.map((row) => <Line key={row.id} row={row} />)}</ul>
        </>
      )}
    </LedgerFrame>
  )
}

function Line({ row }: { row: Journal }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const save = useOrgMutation<Journal, Record<string, unknown>>((body) => ({ path: `accounting/journals/${row.id}`, method: 'PATCH', here: true, body: { version: row.version, ...body } }), () => setEditing(false))
  const live = row.status === 'actif'
  const name = { name: row.code }
  return (
    <li className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="flex flex-wrap items-center gap-2">
            <strong>{row.code}</strong> <span>{row.label}</span>
            {row.auto_validate && <Badge tone="info">{t('accounting.journal.auto')}</Badge>}
            {!live && <Badge>{t('accounting.journal.archived')}</Badge>}
          </p>
          <p className="text-sm text-neutral-600">{[t(`accounting.journal.types.${row.type}`) !== row.label && t(`accounting.journal.types.${row.type}`), row.account_number && `${row.account_number} ${row.account_label}`].filter(Boolean).join(' · ')}</p>
        </div>
        {canHere('journal.manage') && (
          <div className="flex gap-2">
            {live && <Button aria-label={t('accounting.journal.editNamed', name)} onClick={() => setEditing(!editing)}>{t('accounting.edit')}</Button>}
            {row.type !== 'a_nouveaux' && (
              <Button disabled={save.isPending} aria-label={t(live ? 'accounting.journal.archiveNamed' : 'accounting.journal.restoreNamed', name)} onClick={() => save.mutate({ status: live ? 'archive' : 'actif' })}>
                {t(live ? 'accounting.journal.archive' : 'accounting.journal.restore')}
              </Button>
            )}
          </div>
        )}
      </div>
      {!editing && <ErrorMessage error={save.error} />}
      {editing && (
        <Form pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={(v) => save.mutate({ label: v.label, auto_validate: v.auto_validate === 'on' })}>
          <Field name="label" label={t('accounting.journal.label')} defaultValue={row.label} maxLength={100} required />
          <Auto checked={row.auto_validate} />
        </Form>
      )}
    </li>
  )
}

function Auto({ checked }: { checked?: boolean }) {
  const { t } = useTranslation()
  return <label className="flex gap-2 text-sm"><input type="checkbox" name="auto_validate" defaultChecked={checked} /> {t('accounting.journal.autoHelp')}</label>
}

function CreateForm({ used, onDone }: { used: (string | null)[]; onDone: () => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts()
  const [type, setType] = useState<string>('banque')
  const treasury = TREASURY.includes(type)
  const choices = (accounts.data ?? []).filter((a) => a.number.startsWith('5') && postable(a) && !used.includes(a.id))
  const save = useOrgMutation<Journal, Record<string, string>>((v) => ({
    path: 'accounting/journals', here: true, body: { code: v.code, label: v.label, type: v.type, account_id: v.account_id || null, auto_validate: v.auto_validate === 'on' },
  }), onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t('accounting.journal.create')} onSubmit={save.mutate}>
      <Select name="type" label={t('accounting.journal.type')} value={type} onChange={(e) => setType(e.target.value)}>
        {JOURNAL_TYPES.map((k) => <option key={k} value={k}>{t(`accounting.journal.types.${k}`)}</option>)}
      </Select>
      <Field name="code" label={t('accounting.journal.code')} pattern="[A-Za-z0-9]{1,6}" maxLength={6} required />
      <Field name="label" label={t('accounting.journal.label')} maxLength={100} required />
      {treasury && (
        <Select name="account_id" label={t('accounting.journal.account')} defaultValue="" required>
          <option value="" disabled>{t(accounts.data && choices.length === 0 ? 'accounting.journal.noAccount' : 'accounting.journal.chooseAccount')}</option>
          {choices.map((a) => <option key={a.id} value={a.id}>{a.number} {a.label}</option>)}
        </Select>
      )}
      <Auto />
    </Form>
  )
}

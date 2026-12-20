import { useTranslation } from 'react-i18next'
import { Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation, type Note } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

/** Écran du module fictif : il montre qu'un module inactif garde ses données. */
export function DemoPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const notes = useHereQuery<Note[]>('demo/notes')
  const add = useOrgMutation<Note, Record<string, string>>((values) => ({
    path: 'demo/notes',
    body: values,
    here: true,
  }))

  if (!establishmentId) {
    return (
      <AdminPage title={t('menu.demo.notes')}>
        <p>{t('context.chooseEstablishment')}</p>
      </AdminPage>
    )
  }
  return (
    <AdminPage title={t('menu.demo.notes')} loading={notes.isPending} error={notes.error}>
      {notes.data?.length === 0 && <p>{t('demo.none')}</p>}
      <ul className="divide-y">
        {notes.data?.map((note) => (
          <li key={note.id} className="py-2">
            <code className="mr-2 text-sm">{note.number}</code>
            {note.text}
          </li>
        ))}
      </ul>
      {canHere('demo_note.create') && (
        <Form
          onSubmit={add.mutate}
          pending={add.isPending}
          error={add.error}
          submit={t('demo.add')}
        >
          <Field name="text" label={t('demo.text')} required maxLength={500} />
        </Form>
      )}
    </AdminPage>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { SignaturePad } from '@/features/events/SignaturePad'
import { openPdf, upload } from '@/features/socle/billing'
import { PlacePick } from './BatchesPages'
import { CAUSES, moment, only, pieces, useBoard, usePlaces, type Page, type UniformIssue, type UniformPerson } from './model'
import { LinenPage, Pager } from './shared'

/** Uniformes remis contre signature, et ce que chacun a encore (E197). */
export function UniformsPage() {
  const { t } = useTranslation()
  const [giving, setGiving] = useState(false)
  const [all, setAll] = useState(false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const list = useHereQuery<Page<UniformIssue>>(`laundry/uniforms?${new URLSearchParams({ page: String(page), ...(all && { everything: 'true' }), ...(search.trim() && { search: search.trim() }) })}`)
  return (
    <LinenPage title={t('menu.laundry.uniforms')} subtitle={t('laundry.uniforms.help')} loading={list.isPending} error={list.error}
      actions={!giving && <Button variant="primary" onClick={() => setGiving(true)}>{t('laundry.uniforms.give')}</Button>}>
      {giving && <GiveForm onClose={() => setGiving(false)} />}
      <Field type="search" label={t('laundry.uniforms.search')} value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} />
      <label className="flex gap-2"><input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); setPage(1) }} /> {t('laundry.uniforms.showAll')}</label>
      {list.data?.results.length === 0 && <p>{t(all || search ? 'laundry.uniforms.none' : 'laundry.uniforms.noneOut')}</p>}
      {!!list.data?.results.length && <ul className="divide-y">{list.data.results.map((row) => <Issue key={row.id} row={row} />)}</ul>}
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </LinenPage>
  )
}

const ACTIONS = ['swap', 'return', 'lost'] as const

function Issue({ row }: { row: UniformIssue }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [action, setAction] = useState<(typeof ACTIONS)[number] | null>(null)
  const [failure, setFailure] = useState<Error | null>(null)
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{row.person}</strong> <span>{t('laundry.lineOf', { quantity: row.quantity, name: row.linen })}</span>
        {row.held > 0 ? <Badge tone="info">{t('laundry.uniforms.held', { count: row.held })}</Badge> : <Badge tone="good">{t('laundry.uniforms.settled')}</Badge>}
        {row.left && row.held > 0 && <Badge tone="critical">{t('laundry.uniforms.left')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">{[t('laundry.uniforms.givenOn', { date: moment(row.issued_at), name: row.issued_by ?? '—' }), row.returned > 0 && t('laundry.uniforms.returnedOf', { count: row.returned }), row.lost > 0 && t('laundry.uniforms.lostOf', { count: row.lost }), !row.signed && t('laundry.uniforms.paper'), row.note].filter(Boolean).join(' · ')}</p>
      <ErrorMessage error={failure} />
      <div className="flex flex-wrap gap-2">
        {row.held > 0 && !action && ACTIONS.map((a) => <Button key={a} className="min-h-11" aria-label={t(`laundry.uniforms.named.${a}`, { name: row.person })} onClick={() => setAction(a)}>{t(`laundry.uniforms.actions.${a}`)}</Button>)}
        {row.signed && <Button className="min-h-11" onClick={() => { setFailure(null); openPdf(`laundry/uniforms/${row.id}/signature`, { organisationId, establishmentId }).catch(setFailure) }}>{t('laundry.uniforms.signature')}</Button>}
      </div>
      {action && <ActForm key={action} row={row} action={action} onClose={() => setAction(null)} />}
    </li>
  )
}

function ActForm({ row, action, onClose }: { row: UniformIssue; action: (typeof ACTIONS)[number]; onClose: () => void }) {
  const { t } = useTranslation()
  const places = usePlaces()
  const [gesture] = useState(() => crypto.randomUUID())
  const [quantity, setQuantity] = useState(String(row.held))
  const [chosen, setChosen] = useState<{ to?: string; clean?: string }>({})
  const [cause, setCause] = useState<(typeof CAUSES)[number]>('perte')
  const [reason, setReason] = useState('')
  const of = (...states: string[]) => places.data?.filter((p) => states.includes(p.state)) ?? []
  const dirty = of('sale')
  const clean = of('propre')
  const to = chosen.to ?? only(dirty)
  const fresh = chosen.clean ?? only(clean)
  const body = { swap: { dirty_place_id: to, clean_place_id: fresh }, return: { to_place_id: to }, lost: { cause, reason } }[action]
  const send = useOrgMutation(() => ({ path: `laundry/uniforms/${row.id}/${action}`, here: true, body: { gesture_id: gesture, quantity: pieces(quantity), ...body } }), onClose)
  const ready = !!pieces(quantity) && Object.values(body).every((v) => v.trim())
  return (
    <form aria-label={t(`laundry.uniforms.named.${action}`, { name: row.person })} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <p className="text-sm text-neutral-600">{t(`laundry.uniforms.actionHelp.${action}`)}</p>
      <div className="flex flex-wrap items-end gap-3">
        <Field label={t('laundry.quantity')} className="w-24" required inputMode="numeric" pattern="[1-9][0-9]*" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
        {action !== 'lost' && <PlacePick label={t('laundry.uniforms.putIn')} places={action === 'swap' ? dirty : of('sale', 'propre', 'en_reparation')} value={to} onChange={(id) => setChosen({ ...chosen, to: id })} />}
        {action === 'swap' && <PlacePick label={t('laundry.uniforms.takeFrom')} places={clean} value={fresh} onChange={(id) => setChosen({ ...chosen, clean: id })} />}
        {action === 'lost' && <Select label={t('laundry.cause')} value={cause} onChange={(e) => setCause(e.target.value as typeof cause)}>{CAUSES.map((c) => <option key={c} value={c}>{t(`laundry.causes.${c}`)}</option>)}</Select>}
        {action === 'lost' && <Field label={t('laundry.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />}
      </div>
      <ErrorMessage error={places.error ?? send.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" className="min-h-11" disabled={!ready || send.isPending}>{t(`laundry.uniforms.confirm.${action}`)}</Button>
        <Button className="min-h-11" onClick={onClose}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

function GiveForm({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const board = useBoard()
  const places = usePlaces()
  const people = useHereQuery<UniformPerson[]>('laundry/uniforms/people')
  // La même remise, renvoyée après une coupure, ne compte qu'une fois.
  const [gesture] = useState(() => crypto.randomUUID())
  const [values, setValues] = useState({ member: '', name: '', type: '', quantity: '1', from: null as string | null, to: null as string | null, note: '' })
  const [paper, setPaper] = useState(false)
  const [drawn, setDrawn] = useState<Blob | null>(null)
  const set = (part: Partial<typeof values>) => setValues({ ...values, ...part })
  const types = board.data?.types.filter((x) => x.uniform) ?? []
  const clean = places.data?.filter((p) => p.state === 'propre') ?? []
  const service = places.data?.filter((p) => p.state === 'en_service') ?? []
  const from = values.from ?? only(clean)
  const to = values.to ?? only(service)
  const type = values.type || only(types)
  const present = board.data?.places.find((p) => p.id === from)?.lines.find((l) => l.linen_type_id === type)?.quantity ?? 0
  const save = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('data', JSON.stringify({ gesture_id: gesture, linen_type_id: type, from_place_id: from, place_id: to, quantity: pieces(values.quantity), member_id: values.member || null, person_name: values.name, note: values.note, on_paper: paper }))
      if (!paper && drawn) form.append('signature', drawn, 'signature.png')
      return upload<UniformIssue>('laundry/uniforms', { organisationId, establishmentId }, form)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      onClose()
    },
  })
  const ready = type && from && to && pieces(values.quantity) && (values.member || values.name.trim()) && (paper || drawn)
  return (
    <form aria-label={t('laundry.uniforms.give')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <CardTitle action={<Button onClick={onClose}>{t('common.cancel')}</Button>}>{t('laundry.uniforms.give')}</CardTitle>
      <ErrorMessage error={board.error ?? places.error ?? people.error} />
      {board.data && types.length === 0 ? <p>{t('laundry.uniforms.noType')}</p> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <Select label={t('laundry.uniforms.person')} value={values.member} onChange={(e) => set({ member: e.target.value, name: '' })}>
              <option value="">{t('laundry.uniforms.noAccount')}</option>
              {people.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
            {!values.member && <Field label={t('laundry.uniforms.personName')} required maxLength={150} value={values.name} onChange={(e) => set({ name: e.target.value })} />}
            <Select label={t('laundry.uniforms.type')} required value={type} onChange={(e) => set({ type: e.target.value })}>
              <option value="">{t('laundry.choose')}</option>
              {types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </Select>
            <Field label={t('laundry.quantity')} required inputMode="numeric" pattern="[1-9][0-9]*" value={values.quantity} onChange={(e) => set({ quantity: e.target.value })} />
            <PlacePick label={t('laundry.uniforms.takeFrom')} places={clean} value={from} onChange={(id) => set({ from: id })} />
            <PlacePick label={t('laundry.uniforms.countedIn')} places={service} value={to} onChange={(id) => set({ to: id })} />
          </div>
          {type && from && <p className="text-sm text-neutral-600">{t('laundry.present', { count: present })}</p>}
          <Field label={t('laundry.note')} maxLength={200} value={values.note} onChange={(e) => set({ note: e.target.value })} />
          <label className="flex gap-2"><input type="checkbox" checked={paper} onChange={(e) => setPaper(e.target.checked)} /> {t('laundry.uniforms.onPaper')}</label>
          {!paper && <div className="space-y-2"><p className="text-sm font-medium">{t('laundry.uniforms.signHere')}</p><SignaturePad onChange={setDrawn} /></div>}
          <ErrorMessage error={save.error} />
          <Button type="submit" variant="primary" className="min-h-11" disabled={!ready || save.isPending}>{t('laundry.uniforms.confirmGive')}</Button>
        </>
      )}
    </form>
  )
}

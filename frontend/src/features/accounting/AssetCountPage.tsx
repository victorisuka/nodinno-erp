import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { QrCode } from '@/features/account/QrCode'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { SIGHTING_TONES, SIGHTINGS, type AssetCount, type AssetCountRow, type AssetPage, type CountedAsset } from './model'

/** L'étiquette scannée ouvre cette adresse : elle mène à l'inventaire en cours, sur ce bien. */
export function ScannedAssetPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params] = useSearchParams()
  const code = params.get('code') ?? ''
  const counts = useHereQuery<AssetCountRow[]>('accounting/asset-counts')
  const cards = useHereQuery<AssetPage>(`accounting/fixed-assets?${new URLSearchParams({ search: code, page: '1' })}`, !!code)
  const card = cards.data?.results.find((a) => a.code === code)
  const open = counts.data?.find((c) => !c.closed_at && c.establishment_id === (card?.establishment_id ?? establishmentId))
  return (
    <AdminPage title={t('accounting.asset.views.inventaire')} subtitle={code} loading={counts.isPending || cards.isLoading} error={counts.error ?? cards.error}>
      {open ? <Counting id={open.id} code={code} /> : <p>{t('accounting.asset.noOpenCount')} <Link className="underline" to="/immobilisations?view=inventaire">{t('accounting.asset.views.inventaire')}</Link></p>}
      {code && cards.data && !card && <p role="alert">{t('accounting.asset.unknownCode', { code })}</p>}
      {card && <p><Link className="underline" to={`/immobilisations/${card.id}`}>{t('accounting.asset.openCard', { name: card.label })}</Link></p>}
    </AdminPage>
  )
}

export function AssetCountPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  return <AdminPage title={t('accounting.asset.views.inventaire')} back="/immobilisations?view=inventaire"><Counting id={id!} code="" /></AdminPage>
}

const LEFT = 'a_voir'

function Counting({ id, code }: { id: string; code: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<AssetCount>(`accounting/asset-counts/${id}`)
  const [asked, setAsked] = useState(code)
  const [filter, setFilter] = useState('')
  const [said, setSaid] = useState('')
  const sight = useOrgMutation<AssetCount, { code: string; state: string; location: string; note: string }>((body) => ({ path: `accounting/asset-counts/${id}/sightings`, here: true, body }), () => { setSaid(asked); setAsked('') })
  const close = useOrgMutation<AssetCount>(() => ({ path: `accounting/asset-counts/${id}/close`, here: true }))
  if (found.isPending) return <Loading />
  if (found.error) return <ErrorMessage error={found.error} />
  const data = found.data
  const open = !data.closed_at && canHere('fixed_asset.edit')
  const wanted = asked.trim().toUpperCase()
  const row = data.assets.find((a) => a.code === wanted)
  const unseen = data.assets.filter((a) => !a.state).length
  const shown = data.assets.filter((a) => !filter || (filter === LEFT ? !a.state : a.state === filter))
  return (
    <>
      <section className="space-y-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong>{showDates(t('accounting.asset.countOf', { place: data.establishment, day: data.started_on }))}</strong>
          <Badge tone={data.closed_at ? 'good' : 'info'}>{t(data.closed_at ? 'accounting.asset.countClosed' : 'accounting.asset.countOpen')}</Badge>
          <span className="text-sm">{t('accounting.asset.progress', { seen: data.assets.length - unseen, total: data.assets.length })}</span>
        </p>
        {open && (
          <>
            <Field label={t('accounting.asset.scanned')} value={asked} autoComplete="off" onChange={(e) => { setAsked(e.target.value); setSaid(''); sight.reset() }} />
            {said && <p role="status"><Badge tone="good">{t('accounting.asset.noted', { code: said })}</Badge></p>}
            {row && <Sighting key={row.code} row={row} pending={sight.isPending} onSubmit={(body) => sight.mutate({ code: row.code, ...body })} />}
            {asked && !row && <Button disabled={sight.isPending} onClick={() => sight.mutate({ code: wanted, state: 'bon', location: '', note: '' })}>{t('accounting.asset.noteAnyway', { code: wanted })}</Button>}
          </>
        )}
        <ErrorMessage error={sight.error ?? close.error} />
      </section>
      <section className="space-y-3">
        <div className="max-w-xs">
          <Select label={t('accounting.asset.show')} value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">{t('common.all')}</option>
            {[LEFT, ...SIGHTINGS].map((s) => <option key={s} value={s}>{t(`accounting.asset.sightings.${s as (typeof SIGHTINGS)[number] | typeof LEFT}`)}</option>)}
          </Select>
        </div>
        <ul className="divide-y">
          {shown.map((a) => (
            <li key={a.asset_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <p><Link className="font-semibold underline" to={`/immobilisations/${a.asset_id}`}>{a.label}</Link> <span className="text-sm tabular-nums text-neutral-600">{a.code}</span></p>
                <p className="text-sm text-neutral-600">{[a.location, a.note].filter(Boolean).join(' · ')}</p>
              </div>
              <span className="flex items-center gap-2">
                <Badge tone={SIGHTING_TONES[a.state] ?? 'neutral'}>{t(`accounting.asset.sightings.${a.state || LEFT}`)}</Badge>
                {open && <Button aria-label={t('accounting.asset.noteNamed', { name: a.label })} onClick={() => { setAsked(a.code); setSaid(''); window.scrollTo?.({ top: 0 }) }}>{t('accounting.asset.noteIt')}</Button>}
              </span>
            </li>
          ))}
        </ul>
        {open && <Button disabled={close.isPending} onClick={() => { if (window.confirm(t('accounting.asset.closeConfirm', { count: unseen }))) close.mutate(undefined) }}>{t('accounting.asset.closeCount')}</Button>}
        {data.closed_at && <p className="text-sm">{t('accounting.asset.closedBy', { name: data.closed_by })} {unseen > 0 && t('accounting.asset.unseen', { count: unseen })}</p>}
      </section>
    </>
  )
}

function Sighting({ row, pending, onSubmit }: { row: CountedAsset; pending: boolean; onSubmit: (body: { state: string; location: string; note: string }) => void }) {
  const { t } = useTranslation()
  const [location, setLocation] = useState(row.location)
  const [note, setNote] = useState(row.note)
  return (
    <div className="space-y-3 rounded border border-neutral-200 p-3">
      <p><strong>{row.label}</strong> <span className="text-sm text-neutral-600">{row.code}</span></p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t('accounting.asset.location')} value={location} maxLength={100} onChange={(e) => setLocation(e.target.value)} />
        <Field label={t('accounting.asset.note')} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
      </div>
      <div className="flex flex-wrap gap-2">
        {SIGHTINGS.map((s) => <Button key={s} className="min-h-11" variant={s === 'bon' ? 'primary' : 'secondary'} disabled={pending} onClick={() => onSubmit({ state: s, location, note })}>{t(`accounting.asset.sightings.${s}`)}</Button>)}
      </div>
    </div>
  )
}

/** Étiquettes à imprimer : le code QR ouvre l'inventaire sur ce bien avec l'appareil photo du téléphone. */
export function AssetLabelsPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const [page, setPage] = useState(1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  query.set('page_size', '48')
  const found = useHereQuery<AssetPage>(`accounting/fixed-assets?${query}`)
  const rows = found.data?.results.filter((a) => a.status !== 'sortie') ?? []
  return (
    <AdminPage title={t('accounting.asset.labels')} back="/immobilisations" loading={found.isPending} error={found.error}
      actions={<Button disabled={rows.length === 0} onClick={() => window.print()}>{t('stay.print')}</Button>}>
      <p className="text-sm text-neutral-600 print:hidden">{t('accounting.asset.labelsHelp')}</p>
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 print:grid-cols-4">
        {rows.map((a) => (
          <li key={a.id} className="break-inside-avoid space-y-1 rounded border border-neutral-300 p-2 text-center text-xs">
            <div className="mx-auto w-28 [&_img]:h-auto [&_img]:w-28 [&_img]:border-0 [&_img]:p-0"><QrCode value={`${window.location.origin}/immobilisations/inventaire?code=${encodeURIComponent(a.code)}`} label={t('accounting.asset.qrOf', { code: a.code })} /></div>
            <p className="font-semibold">{a.code}</p>
            <p>{a.label}</p>
          </li>
        ))}
      </ul>
      {(page > 1 || found.data?.next) && (
        <div className="flex gap-2 print:hidden">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!found.data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

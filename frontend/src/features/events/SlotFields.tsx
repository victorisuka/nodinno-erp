import { useTranslation } from 'react-i18next'
import { Badge, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { AVAILABLE_TONES, LAYOUTS, ready, shown, span, timed, type Availability, type Layout, type SlotDraft, type SpaceState } from './model'

/** Espace, heures et matériel. La disponibilité se relit à chaque changement (8.3). */
export function SlotFields({ draft, onChange, slotId, guestsAbove }: {
  draft: SlotDraft
  onChange: (draft: SlotDraft) => void
  /** Créneau que l'on modifie : il ne se gêne pas lui-même. */
  slotId?: string
  /** Le nombre de personnes est déjà demandé plus haut. */
  guestsAbove?: boolean
}) {
  const { t } = useTranslation()
  const set = (values: Partial<SlotDraft>) => onChange({ ...draft, ...values })
  const asked = new URLSearchParams({ starts_at: draft.starts_at, ends_at: draft.ends_at, layout: draft.layout, guests: String(Number(draft.guests) || 0) })
  if (draft.setup) asked.set('setup_minutes', draft.setup)
  if (draft.teardown) asked.set('teardown_minutes', draft.teardown)
  if (slotId) asked.set('slot_id', slotId)
  const found = useHereQuery<Availability>(`events/availability?${asked}`, timed(draft))
  const chosen = found.data?.spaces.find((s) => s.space_id === draft.space_id)
  return (
    <>
      <Field type="datetime-local" label={t('banquets.startsAt')} value={draft.starts_at} required onChange={(e) => set({ starts_at: e.target.value })} />
      <Field type="datetime-local" label={t('banquets.endsAt')} value={draft.ends_at} min={draft.starts_at} required onChange={(e) => set({ ends_at: e.target.value })} />
      <Select label={t('banquets.layout')} value={draft.layout} onChange={(e) => set({ layout: e.target.value as Layout })}>
        {LAYOUTS.map((name) => <option key={name} value={name}>{t(`banquets.layouts.${name}`)}</option>)}
      </Select>
      {!guestsAbove && <Field type="number" min={1} label={t('banquets.guests')} value={draft.guests} required onChange={(e) => set({ guests: e.target.value })} />}
      <Field type="number" min={0} label={t('banquets.setup')} value={draft.setup} placeholder={chosen ? String(chosen.setup_minutes) : t('banquets.asSet')} onChange={(e) => set({ setup: e.target.value })} />
      <Field type="number" min={0} label={t('banquets.teardown')} value={draft.teardown} placeholder={chosen ? String(chosen.teardown_minutes) : t('banquets.asSet')} onChange={(e) => set({ teardown: e.target.value })} />
      {!timed(draft) && <p className="text-sm text-neutral-600">{t('banquets.hoursFirst')}</p>}
      <ErrorMessage error={found.error} />
      {timed(draft) && found.isPending && <Loading />}
      {timed(draft) && found.data && (
        <>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-neutral-700">{t('banquets.space')}</legend>
            {found.data.spaces.length === 0 && <p>{t('banquets.noSpace')}</p>}
            <ul className="divide-y">
              {found.data.spaces.map((space) => (
                <SpaceChoice key={space.space_id} space={space} checked={draft.space_id === space.space_id}
                  onPick={() => set({ space_id: space.space_id })}
                  onMove={(starts_at, ends_at) => set({ space_id: space.space_id, starts_at, ends_at })} />
              ))}
            </ul>
          </fieldset>
          {found.data.resources.length > 0 && (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium text-neutral-700">{t('banquets.resources')}</legend>
              <div className="flex flex-wrap gap-3">
                {found.data.resources.map((r) => (
                  <Field key={r.id} type="number" min={0} label={t('banquets.resourceLeft', { name: r.name, left: r.left })} value={draft.resources[r.id] ?? ''}
                    aria-invalid={Number(draft.resources[r.id] ?? 0) > r.left || undefined}
                    onChange={(e) => set({ resources: { ...draft.resources, [r.id]: e.target.value } })} />
                ))}
              </div>
            </fieldset>
          )}
        </>
      )}
      {chosen?.state === 'occupe' && ready(draft) && <p className="text-sm">{t('banquets.takenHelp')}</p>}
    </>
  )
}

function SpaceChoice({ space, checked, onPick, onMove }: { space: SpaceState; checked: boolean; onPick: () => void; onMove: (from: string, to: string) => void }) {
  const { t } = useTranslation()
  // Prise, elle se demande quand même : une option de second rang l'attendra.
  const possible = space.state === 'libre' || space.state === 'occupe'
  return (
    <li className="space-y-1 py-2">
      <label className="flex min-h-11 flex-wrap items-center gap-3">
        <input type="radio" className="size-5" name="space" checked={checked} disabled={!possible} onChange={onPick} />
        <strong>{space.name}</strong>
        <Badge tone={AVAILABLE_TONES[space.state]}>{t(`banquets.availability.${space.state}`)}</Badge>
        {space.capacity !== null && <span className="text-sm text-neutral-600">{t('banquets.capacity', { count: space.capacity })}</span>}
      </label>
      {space.conflicts.map((c) => <p key={`${c.label}${c.starts_at}`} className="text-sm text-neutral-600">{t('banquets.heldBy', { label: c.label, span: span(c.starts_at, c.ends_at) })}</p>)}
      {space.nearest.length > 0 && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {t('banquets.nearest')}
          {space.nearest.map((n) => <button key={n.starts_at} type="button" className="underline" onClick={() => onMove(n.starts_at, n.ends_at)}>{shown(n.starts_at)}</button>)}
        </p>
      )}
      {possible && <Warnings names={space.warnings} />}
    </li>
  )
}

export function Warnings({ names }: { names: SpaceState['warnings'] }) {
  const { t } = useTranslation()
  return names.map((name) => <p key={name} className="text-sm text-amber-800">{t(`banquets.warnings.${name}`)}</p>)
}

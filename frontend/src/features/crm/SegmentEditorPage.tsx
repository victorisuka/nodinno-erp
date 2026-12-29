import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { SegmentRuleEditor } from './SegmentRuleEditor'
import { complete, emptyRule, sentence, type Labels, type Options, type Rule, type Segment } from './segments'
import { CrmPage } from './shared'

type Preview = components['schemas']['SegmentPreview']

/** Règle, phrase lisible, compte en direct et exemples (E240). */
export function SegmentEditorPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const [search] = useSearchParams()
  const { establishmentId } = useOrganisation()
  const from = id ?? search.get('copie')
  const source = useHereQuery<Segment>(`crm/segments/${from}`, !!from)
  // Un segment garde sa portée ; une copie la reprend.
  const whole = !!from && source.data?.establishment === ''
  const options = useHereQuery<Options>(`crm/segments/options?group=${whole}`, !from || !!source.data)
  const model = search.get('modele')
  const provided = options.data?.provided.find((p) => p.code === model)
  const ready = !!options.data && (!from || !!source.data)
  return (
    <CrmPage title={t(id ? 'segments.edit' : 'segments.new')} back={id ? `/segments/${id}` : '/segments'}
      loading={!ready && !!establishmentId && !options.error && !source.error} error={options.error ?? source.error}>
      {ready && options.data && (
        <div>
          <Editor key={`${from}${model}`} id={id} version={source.data?.version} options={options.data} whole={whole} fixed={!!from}
          startName={id ? source.data?.name ?? '' : provided ? t(`segments.provided.${provided.code}`) : ''}
          startRule={source.data?.rule ?? provided?.rule ?? emptyRule()} startLabels={source.data?.labels ?? {}} />
        </div>
      )}
    </CrmPage>
  )
}

function Editor({ id, version, options: first, whole: start, fixed, startName, startRule, startLabels }: {
  id?: string; version?: number; options: Options; whole: boolean; fixed: boolean
  startName: string; startRule: Rule; startLabels: Labels
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [whole, setWhole] = useState(start)
  // La règle commencée reste à l'écran pendant que les listes du groupe arrivent.
  const wider = useHereQuery<Options>('crm/segments/options?group=true', whole && !start)
  const options = (whole && wider.data) || first
  const [name, setName] = useState(startName)
  const [rule, setRule] = useState(startRule)
  const [extra, setExtra] = useState(startLabels)
  const labels: Labels = { ...extra, ...Object.fromEntries(Object.values(options.choices).flatMap((list) => Object.entries(list).filter(([, label]) => label))) }
  const save = useOrgMutation<Segment, void>(() => (id
    ? { path: `crm/segments/${id}`, method: 'PUT', here: true, body: { name, rule, version } }
    : { path: 'crm/segments', here: true, body: { name, rule, group: whole } }), (row) => navigate(`/segments/${row.id}`))
  const whether = complete(rule, options.criteria)
  return (
    <form className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
      <div className="space-y-4">
        <section className="card grid grid-cols-1 gap-4">
          <Field label={t('segments.name')} value={name} required maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} />
          {!fixed && options.group && (
            <Select label={t('segments.scope')} value={whole ? 'group' : 'here'} onChange={(e) => setWhole(e.target.value === 'group')}>
              <option value="here">{t('segments.here')}</option><option value="group">{t('segments.wholeGroup')}</option>
            </Select>
          )}
        </section>
        <SegmentRuleEditor rule={rule} onChange={setRule} options={options} labels={labels} onLabel={(pk, label) => setExtra({ ...extra, [pk]: label })} />
      </div>
      <section className="card space-y-3 lg:sticky lg:top-4">
        <CardTitle>{t('segments.result')}</CardTitle>
        <p>{sentence(rule, labels, options.currency, t) || t('segments.noRule')}</p>
        <Count rule={rule} ready={whether} whole={whole} />
        <p className="text-sm text-neutral-600">{t('segments.noRight')}</p>
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={!whether || !name.trim() || save.isPending}>{t('profile.save')}</Button>
          <Link className="self-center underline" to={id ? `/segments/${id}` : '/segments'}>{t('common.cancel')}</Link>
        </div>
      </section>
    </form>
  )
}

const PAUSE = 400

function Count({ rule, ready, whole }: { rule: Rule; ready: boolean; whole: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const text = JSON.stringify(rule)
  const [asked, setAsked] = useState(text)
  // On compte quand la main s'arrête, pas à chaque chiffre.
  useEffect(() => {
    const timer = setTimeout(() => setAsked(text), PAUSE)
    return () => clearTimeout(timer)
  }, [text])
  const preview = useQuery({
    queryKey: ['org', organisationId, 'here', establishmentId, 'segment-preview', whole, asked],
    queryFn: () => request<Preview>('crm/segments/preview', { method: 'POST', body: { rule: JSON.parse(asked), group: whole }, organisationId, establishmentId }),
    enabled: ready && asked === text,
    retry: false,
  })
  if (!ready) return <p className="text-neutral-600">{t('segments.incomplete')}</p>
  if (preview.error) return <ErrorMessage error={preview.error} />
  const found = asked === text ? preview.data : undefined
  return (
    <div className="space-y-2" role="status">
      <p className="text-2xl font-semibold tabular-nums">{found ? t('segments.people', { count: found.size }) : t('segments.counting')}</p>
      {!!found?.examples.length && <p className="text-sm">{t('segments.examples', { names: found.examples.map((p) => p.name).join(', ') })}</p>}
      {found?.paid && <p className="text-sm">{t('segments.paid', { amount: amount(found.paid.amount, found.paid.currency) })}</p>}
      {found?.paid?.complete === false && <p className="text-sm text-neutral-600">{t('segments.unconverted')}</p>}
    </div>
  )
}

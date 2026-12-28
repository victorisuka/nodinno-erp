import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { Logo } from '@/components/Logo'
import { cn } from '@/lib/utils'
import { chooseCode, deviceKey, forgetDevice, identify, isOffline, isUndeclared, keepDevice, keepForLater, keepPlace, lastPlace, pairDevice, punch, readPlace, sync, waiting } from './clock'
import type { ClockPerson, ClockPlace, EntryKind } from './model'

const EVERY = 60_000
const IDLE = 30_000
const SHOWN = 6_000
const OFFLINE_KINDS: EntryKind[] = ['arrivee', 'depart', 'pause', 'reprise']
const DIGITS = ['1', '2', '3', '4', '5', '6', '7', '8', '9']

type Who = { number: string; code: string }
type Step =
  | { name: 'idle'; error?: unknown }
  | { name: 'person'; who: Who; person: ClockPerson; error?: unknown }
  | { name: 'offline'; who: Who; error?: unknown }
  | { name: 'done'; text: string; time: string; person?: string; late: boolean }

/** E214 : tablette à l'entrée du personnel. Aucune session ; seule sa clé la fait connaître. */
export function ClockPage() {
  const { t } = useTranslation()
  const [place, setPlace] = useState<ClockPlace | null>(() => (deviceKey() ? lastPlace() : null))
  const [paired, setPaired] = useState(() => !!deviceKey())
  const [error, setError] = useState<unknown>(null)
  const [online, setOnline] = useState(true)
  const [queued, setQueued] = useState(() => waiting().length)
  const [refused, setRefused] = useState(0)

  const refresh = useCallback(async () => {
    try {
      const found = await readPlace()
      keepPlace(found)
      setPlace(found)
      setOnline(true)
      setError(null)
      if (waiting().length > 0) {
        const lost = await sync()
        setRefused((n) => n + lost)
        await readPlace()
      }
    } catch (failure) {
      if (isUndeclared(failure)) { forgetDevice(); setPaired(false) }
      if (isOffline(failure)) setOnline(false)
      else setError(failure)
    }
    setQueued(waiting().length)
  }, [])

  useEffect(() => {
    if (!paired) return
    const first = setTimeout(() => void refresh())
    const timer = setInterval(() => void refresh(), EVERY)
    const back = () => void refresh()
    window.addEventListener('online', back)
    return () => { clearTimeout(first); clearInterval(timer); window.removeEventListener('online', back) }
  }, [paired, refresh])

  if (!paired) return <Pair error={error} queued={queued} onPaired={(found) => { setError(null); setPlace(found); setPaired(true) }} />
  if (!place) return <Frame>{online && !error ? <Loading /> : <><ErrorMessage error={error ?? new Error()} /><Button onClick={() => void refresh()}>{t('common.retry')}</Button></>}</Frame>
  return (
    <Frame place={place}>
      <Clocking place={place} online={online} onOffline={() => setOnline(false)} onQueued={() => setQueued(waiting().length)} />
      <footer className="space-y-1 text-center text-sm text-neutral-600" aria-live="polite">
        {!online && <p className="font-semibold text-amber-900">{t('hr.clock.offline')}</p>}
        {queued > 0 && <p>{t('hr.clock.queued', { count: queued })}</p>}
        {refused > 0 && <p>{t('hr.clock.refused', { count: refused })} <button type="button" className="underline" onClick={() => setRefused(0)}>{t('common.close')}</button></p>}
        <ErrorMessage error={error} />
      </footer>
    </Frame>
  )
}

function Frame({ place, children }: { place?: ClockPlace; children: ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-3xl flex-col gap-5 px-4 py-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <Logo />
        {place && <p className="text-right text-sm text-neutral-600"><strong className="text-neutral-900">{place.establishment}</strong><br />{place.name}</p>}
      </header>
      {children}
    </main>
  )
}

function Pair({ error, queued, onPaired }: { error: unknown; queued: number; onPaired: (place: ClockPlace) => void }) {
  const { t } = useTranslation()
  const [failure, setFailure] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  async function pair({ code }: Record<string, string>) {
    setBusy(true)
    try {
      const { key, ...place } = await pairDevice(code)
      keepDevice(key)
      keepPlace(place)
      onPaired(place)
    } catch (problem) {
      setFailure(problem)
      setBusy(false)
    }
  }
  return (
    <Frame>
      <section className="card space-y-4">
        <h1 className="text-2xl font-semibold">{t('hr.clock.title')}</h1>
        <p>{t('hr.clock.pairHelp')}</p>
        {!failure && <ErrorMessage error={error} />}
        {queued > 0 && <p className="text-amber-900">{t('hr.clock.leftBehind', { count: queued })}</p>}
        <Form submit={t('hr.clock.pair')} pending={busy} error={failure} onSubmit={(v) => void pair(v)}>
          <Field name="code" label={t('hr.clock.pairingCode')} placeholder="ABCD-2345" className="uppercase tracking-widest" autoComplete="off" maxLength={20} required />
        </Form>
      </section>
    </Frame>
  )
}

const clockText = (moment: Date | string, zone: string) => new Date(moment).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', timeZone: zone })

/** Grande horloge, à l'heure du serveur et de l'établissement. */
function BigClock({ place }: { place: ClockPlace }) {
  const [now, setNow] = useState(() => Date.now())
  // Recalculé à chaque réponse du serveur ; hors ligne, le dernier écart connu reste.
  const [shift, setShift] = useState({ of: '', by: 0 })
  if (shift.of !== place.now) setShift({ of: place.now, by: Math.abs(Date.parse(place.now) - now) < 12 * 3_600_000 ? Date.parse(place.now) - now : 0 })
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const moment = new Date(now + shift.by)
  return (
    <div className="text-center">
      <p className="font-display text-6xl font-semibold tabular-nums tracking-tight">{clockText(moment, place.timezone)}</p>
      <p className="text-neutral-600">{moment.toLocaleDateString('fr-FR', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', timeZone: place.timezone })}</p>
    </div>
  )
}

function Clocking({ place, online, onOffline, onQueued }: { place: ClockPlace; online: boolean; onOffline: () => void; onQueued: () => void }) {
  const { t } = useTranslation()
  const [step, setStep] = useState<Step>({ name: 'idle' })
  const [busy, setBusy] = useState(false)
  // Un geste garde le même numéro, qu'il passe par le réseau ou par la file.
  const [gesture, setGesture] = useState('')

  // Personne ne laisse son nom à l'écran : retour à l'accueil sans geste.
  useEffect(() => {
    if (step.name === 'idle') return
    const timer = setTimeout(() => setStep({ name: 'idle' }), step.name === 'done' ? SHOWN : IDLE)
    return () => clearTimeout(timer)
  }, [step])

  async function during(act: () => Promise<void>) {
    setBusy(true)
    try { await act() } finally { setBusy(false) }
  }

  const enter = (who: Who) => during(async () => {
    setGesture(crypto.randomUUID())
    if (!online) return setStep({ name: 'offline', who })
    try {
      setStep({ name: 'person', who, person: await identify(who.number, who.code) })
    } catch (error) {
      if (!isOffline(error)) return setStep({ name: 'idle', error })
      onOffline()
      setStep({ name: 'offline', who })
    }
  })

  async function later(who: Who, kind: EntryKind, person?: string) {
    const at = new Date()
    try {
      await keepForLater(place.public_key, { ...who, kind, id: gesture, at })
      onQueued()
      setStep({ name: 'done', text: t(`hr.time.kinds.${kind}`), time: clockText(at, place.timezone), person, late: true })
    } catch {
      setStep({ name: 'offline', who, error: t('hr.clock.cannotKeep') })
    }
  }

  const press = (kind: EntryKind) => during(async () => {
    if (step.name === 'offline') return later(step.who, kind)
    if (step.name !== 'person') return
    try {
      const done = await punch(step.person.ticket, kind, gesture)
      setStep({ name: 'done', text: t(`hr.time.kinds.${done.kind}`), time: clockText(done.at, place.timezone), person: done.name, late: false })
    } catch (error) {
      if (!isOffline(error)) return setStep({ name: 'idle', error })
      onOffline()
      await later(step.who, kind, step.person.name)
    }
  })

  if (step.name === 'done') {
    return (
      <section role="status" className="flex flex-1 flex-col items-center justify-center gap-2 rounded-lg bg-emerald-50 p-6 text-center">
        {step.person && <p className="text-3xl font-semibold">{step.person}</p>}
        <p className="text-2xl">{step.text}</p>
        <p className="font-display text-7xl font-semibold tabular-nums">{step.time}</p>
        {step.late && <p className="max-w-md">{t(step.person ? 'hr.clock.keptNamed' : 'hr.clock.kept')}</p>}
        <Button className="mt-4 min-h-14 px-8 text-lg" onClick={() => setStep({ name: 'idle' })}>{t('hr.clock.nextPerson')}</Button>
      </section>
    )
  }
  if (step.name === 'idle') {
    return (
      <div className="flex flex-1 flex-col justify-center gap-5">
        <BigClock place={place} />
        <Keypad busy={busy} error={step.error} onEnter={(who) => void enter(who)} />
      </div>
    )
  }
  const person = step.name === 'person' ? step.person : null
  if (person?.must_choose && step.name === 'person') {
    return <Choose who={step.who} name={person.name} onCancel={() => setStep({ name: 'idle' })} onChosen={(code) => setStep({ name: 'person', who: { ...step.who, code }, person: { ...person, must_choose: false } })} />
  }
  const kinds = person ? person.options : OFFLINE_KINDS
  return (
    <section className="flex flex-1 flex-col items-center justify-center gap-5 text-center">
      {person?.photo && <img src={person.photo} alt="" className="size-32 rounded-full object-cover" />}
      <div className="space-y-1">
        <h1 className="text-4xl font-semibold">{person ? person.name : t('hr.clock.whichOffline')}</h1>
        <p className="text-lg text-neutral-600">{person
          ? t(`hr.clock.states.${person.state}`, { time: person.since ? clockText(person.since, place.timezone) : '' })
          : t('hr.clock.offlineHelp')}</p>
      </div>
      {step.name === 'offline' && typeof step.error === 'string' && <p role="alert" className="font-semibold text-red-700">{step.error}</p>}
      <div className={cn('grid w-full max-w-xl gap-3', !person && 'sm:grid-cols-2')}>
        {kinds.map((kind, i) => (
          <Button key={kind} variant={person && i === 0 ? 'primary' : 'secondary'} disabled={busy} className={person && i === 0 ? 'min-h-28 text-3xl' : 'min-h-20 text-xl'} onClick={() => void press(kind)}>
            {t(`hr.clock.press.${kind}`)}
          </Button>
        ))}
      </div>
      <Button className="min-h-12" onClick={() => setStep({ name: 'idle' })}>{t('common.cancel')}</Button>
    </section>
  )
}

/** Matricule puis code ; le code ne s'affiche jamais. */
function Keypad({ busy, error, onEnter }: { busy: boolean; error?: unknown; onEnter: (who: Who) => void }) {
  const { t } = useTranslation()
  const [number, setNumber] = useState('')
  const [code, setCode] = useState('')
  const [onCode, setOnCode] = useState(false)
  const [letters, setLetters] = useState(false)
  const ready = number.trim() !== '' && code.length >= 4 && !busy
  const press = (digit: string) => (onCode ? setCode((v) => (v + digit).slice(0, 8)) : setNumber((v) => (v + digit).slice(0, 30)))
  const erase = () => (onCode ? setCode(code.slice(0, -1)) : setNumber(number.slice(0, -1)))
  function next() {
    if (!onCode) return setOnCode(true)
    if (!ready) return
    onEnter({ number: number.trim(), code })
    setNumber('')
    setCode('')
    setOnCode(false)
  }
  const field = 'control w-full text-center text-2xl'
  return (
    <form className="mx-auto w-full max-w-sm space-y-4" onSubmit={(e) => { e.preventDefault(); next() }}>
      <ErrorMessage error={error} />
      <div className="space-y-3">
        <label className="block space-y-1.5"><span className="block text-sm font-medium">{t('hr.clock.number')}</span>
          <input className={cn(field, !onCode && 'ring-2 ring-brand-600')} value={number} inputMode={letters ? 'text' : 'none'} autoComplete="off" maxLength={30} onFocus={() => setOnCode(false)} onChange={(e) => setNumber(e.target.value)} />
        </label>
        <label className="block space-y-1.5"><span className="block text-sm font-medium">{t('hr.clock.code')}</span>
          <input className={cn(field, 'tracking-widest', onCode && 'ring-2 ring-brand-600')} type="password" value={code} inputMode="none" autoComplete="off" maxLength={8} onFocus={() => setOnCode(true)} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
        </label>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {DIGITS.map((d) => <Button key={d} className="min-h-14 text-xl" onClick={() => press(d)}>{d}</Button>)}
        <Button className="min-h-14 text-xl" aria-label={t('hr.clock.erase')} onClick={erase}>⌫</Button>
        <Button className="min-h-14 text-xl" onClick={() => press('0')}>0</Button>
        <Button type="submit" className="min-h-14" disabled={onCode ? !ready : number.trim() === ''}>{t(onCode ? 'hr.clock.enter' : 'common.next')}</Button>
      </div>
      <button type="button" className="mx-auto block text-sm text-neutral-600 underline" onClick={() => setLetters(!letters)}>{t(letters ? 'hr.clock.digitsOnly' : 'hr.clock.letters')}</button>
    </form>
  )
}

/** Premier usage : la personne remplace le code provisoire ; plus personne d'autre ne le connaît. */
function Choose({ who, name, onChosen, onCancel }: { who: Who; name: string; onChosen: (code: string) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const [error, setError] = useState<unknown>(null)
  const [differ, setDiffer] = useState(false)
  const [busy, setBusy] = useState(false)
  async function save({ code, again }: Record<string, string>) {
    setDiffer(code !== again)
    if (code !== again) return
    setBusy(true)
    try {
      await chooseCode(who.number, who.code, code)
      onChosen(code)
    } catch (failure) {
      setError(failure)
      setBusy(false)
    }
  }
  const digits = { type: 'password', inputMode: 'numeric', autoComplete: 'off', pattern: '[0-9]{4,8}', minLength: 4, maxLength: 8, required: true } as const
  return (
    <section className="card mx-auto w-full max-w-md space-y-4">
      <h1 className="text-2xl font-semibold">{t('hr.clock.chooseTitle', { name })}</h1>
      <p>{t('hr.clock.chooseHelp')}</p>
      <Form submit={t('hr.clock.choose')} pending={busy} error={error} onSubmit={(v) => void save(v)}>
        <Field name="code" label={t('hr.clock.newCode')} {...digits} />
        <Field name="again" label={t('hr.clock.again')} {...digits} />
      </Form>
      {differ && <p role="alert" className="text-red-700">{t('hr.clock.differ')}</p>}
      <Button onClick={onCancel}>{t('common.cancel')}</Button>
    </section>
  )
}

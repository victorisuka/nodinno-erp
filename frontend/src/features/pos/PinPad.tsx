import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui'

const DIGITS = ['1', '2', '3', '4', '5', '6', '7', '8', '9']

/** Clavier d'un code PIN : le code n'est jamais affiché, et s'efface après chaque essai. */
export function PinPad({ label, submit, pending, onSubmit }: {
  label: string
  submit: string
  pending: boolean
  onSubmit: (pin: string) => void
}) {
  const { t } = useTranslation()
  const [pin, setPin] = useState('')
  const pad = useRef<HTMLDivElement>(null)
  // Dans un panneau déjà long, le clavier entier doit se voir sans défiler.
  useEffect(() => { pad.current?.scrollIntoView?.({ block: 'nearest' }) }, [])
  const press = (digit: string) => setPin((old) => (old.length < 8 ? old + digit : old))
  const send = () => {
    if (pin.length < 4 || pending) return
    onSubmit(pin)
    setPin('')
  }
  return (
    <div ref={pad} className="mx-auto w-full max-w-xs space-y-3">
      {/* inputMode none : un clavier physique marche, celui de la tablette ne s'ouvre pas. */}
      <input type="password" inputMode="none" autoComplete="off" aria-label={label} value={pin} maxLength={8}
        className="control w-full text-center text-2xl tracking-widest"
        onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); send() } }} />
      <div className="grid grid-cols-3 gap-2">
        {DIGITS.map((digit) => <Button key={digit} className="min-h-14 text-xl" onClick={() => press(digit)}>{digit}</Button>)}
        <Button className="min-h-14" aria-label={t('pos.pin.erase')} onClick={() => setPin(pin.slice(0, -1))}>⌫</Button>
        <Button className="min-h-14 text-xl" onClick={() => press('0')}>0</Button>
        <Button variant="primary" className="min-h-14" disabled={pin.length < 4 || pending} onClick={send}>{submit}</Button>
      </div>
    </div>
  )
}

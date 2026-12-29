import type { Dispatch, SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { keyOf, type Answers } from './model'

type Asked = {
  purpose: string
  text_id: string
  body: string
  choices: { contact_id: string; channel: string; label: string }[]
}

/**
 * Questions lues par le client : le texte publié, puis Oui et Non, de même taille et de même
 * couleur. Rien n'est choisi d'avance (RG-ACC-02).
 */
export function Questions({ questions, answers, onChange }: { questions: Asked[]; answers: Answers; onChange: Dispatch<SetStateAction<Answers>> }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-6">
      {questions.map((q) => (
        <section key={q.text_id} className="space-y-3">
          <h2 className="font-semibold">{t(`preferences.purposes.${q.purpose}`)}</h2>
          <p className="whitespace-pre-line">{q.body}</p>
          <ul className="space-y-3">
            {q.choices.map((c) => {
              const key = keyOf(q.text_id, c.contact_id, c.channel)
              return (
                <YesNo key={key} label={`${t(`preferences.channels.${c.channel}`)} · ${c.label}`} value={answers[key]}
                  named={t(`preferences.purposes.${q.purpose}`)} onChange={(value) => onChange((old) => ({ ...old, [key]: value }))} />
              )
            })}
          </ul>
        </section>
      ))}
    </div>
  )
}

export function YesNo({ label, named, value, onChange, noYes = false }: {
  label: string
  named: string
  value: Answers[string] | undefined
  onChange: (value: Answers[string]) => void
  /** Le client ne peut que refuser ici ; l'écran dit pourquoi. */
  noYes?: boolean
}) {
  const { t } = useTranslation()
  return (
    <li className="flex flex-wrap items-center justify-between gap-3" role="group" aria-label={`${named} · ${label}`}>
      <span className="min-w-0 break-words">{label}</span>
      <span className="flex gap-2">
        {(['accord', 'refus'] as const).map((answer) => (
          <button key={answer} type="button" aria-pressed={value === answer} disabled={noYes && answer === 'accord'} onClick={() => onChange(answer)}
            className={cn('min-h-12 w-24 rounded border-2 px-4 font-semibold disabled:opacity-40',
              value === answer ? 'border-brand-700 bg-brand-100 text-brand-900' : 'border-neutral-300 bg-white text-neutral-800')}>
            {t(answer === 'accord' ? 'preferences.yes' : 'preferences.no')}
          </button>
        ))}
      </span>
    </li>
  )
}

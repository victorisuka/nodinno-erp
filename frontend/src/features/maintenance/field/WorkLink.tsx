import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ApiError } from '@/api/client'
import { useFlush, useWhere } from './hooks'
import { enter, stuck, useWork } from './store'

const AGAIN = 15_000

/** Sur tous les écrans du technicien : garde ses gestes, les envoie au retour du réseau et le dit. */
export function WorkLink() {
  const { t } = useTranslation()
  const where = useWhere()
  const flush = useFlush()
  const { gestures, cut, problem } = useWork()
  const blocked = stuck(gestures)
  const waiting = gestures.filter((g) => !blocked.has(g.order_id)).length

  useEffect(() => {
    if (!where) return
    enter(where)
    // Le navigateur peut vider ce qu'il garde quand la place manque : on lui demande de n'en rien faire.
    void navigator.storage?.persist?.()
    const back = () => void flush()
    window.addEventListener('online', back)
    return () => window.removeEventListener('online', back)
  }, [where, flush])

  useEffect(() => {
    if (!waiting) return
    const first = setTimeout(() => void flush())
    const timer = setInterval(() => void flush(), AGAIN)
    return () => { clearTimeout(first); clearInterval(timer) }
  }, [waiting, flush])

  if (!where) return null
  const signedOut = problem instanceof ApiError && ['SESSION_EXPIREE', 'NON_AUTHENTIFIE'].includes(problem.code)
  return (
    <>
      {waiting > 0 && (cut || problem !== null) && (
        <div role="status" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-amber-400 bg-amber-100 px-5 py-2.5 text-sm text-amber-950 print:hidden">
          {cut && <strong>{t('maintenance.field.offline')}</strong>}
          <span>{t('maintenance.field.waiting', { count: waiting })}</span>
          {signedOut ? <Link to="/connexion" className="underline">{t('login.submit')}</Link> : problem instanceof Error && <span>{problem.message}</span>}
        </div>
      )}
      {blocked.size > 0 && (
        <div role="status" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-red-300 bg-red-50 px-5 py-2.5 text-sm text-red-900 print:hidden">
          <span>{t('maintenance.field.blocked', { count: blocked.size })}</span>
          <Link to={`/mes-ordres/${[...blocked][0]}`} className="underline">{t('maintenance.field.see')}</Link>
        </div>
      )}
    </>
  )
}

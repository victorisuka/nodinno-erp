import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import type { Answer, Review } from './surveys'

/** Ouvrir une réclamation, ou masquer des propos injurieux : jamais supprimer (RG-AVI-01). */
export function OpinionActions({ row, path }: { row: Answer | Review; path: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [hiding, setHiding] = useState(false)
  const [reason, setReason] = useState('')
  const open = useOrgMutation<{ complaint_id: string }, void>(() => ({ path: `${path}/complaint`, here: true }), (made) => navigate(`/reclamations/${made.complaint_id}`))
  const hide = useOrgMutation<unknown, void>(() => ({ path: `${path}/hide`, here: true, body: { reason } }), () => setHiding(false))
  const handles = canHere('complaint.handle')
  return (
    <div className="space-y-2">
      {row.complaint_id && <p className="text-sm">{t('reviews.complaint')} {handles ? <Link className="underline" to={`/reclamations/${row.complaint_id}`}>{row.complaint}</Link> : row.complaint}</p>}
      {row.hidden && <p className="text-sm text-neutral-600">{t('reviews.hidden', { reason: row.hidden_reason })}</p>}
      {!row.hidden && (
        <div className="flex flex-wrap gap-2">
          {row.to_propose && handles && <Button variant="primary" disabled={open.isPending} onClick={() => open.mutate()}>{t('reviews.openComplaint')}</Button>}
          {canHere('guest_review.manage') && <Button onClick={() => setHiding(!hiding)}>{t(hiding ? 'common.cancel' : 'reviews.hide')}</Button>}
        </div>
      )}
      {hiding && !row.hidden && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); hide.mutate() }}>
          <Field label={t('reviews.hideReason')} required maxLength={300} autoComplete="off" value={reason} onChange={(e) => setReason(e.target.value)} />
          <Button type="submit" disabled={!reason.trim() || hide.isPending}>{t('reviews.hideNow')}</Button>
          <p className="w-full text-sm text-neutral-600">{t('reviews.hideHelp')}</p>
        </form>
      )}
      <ErrorMessage error={open.error ?? hide.error} />
    </div>
  )
}

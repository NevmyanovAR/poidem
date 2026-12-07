import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Camera, X } from 'lucide-react'
import { useAppData } from '../state/context'
import { useResource } from './admin/common'
import { useAutoRefresh } from '../lib/autoRefresh'
import type { ModerationCase } from '../api/moderationActions'
import { correctionUrl } from '../lib/moderationPresentation'
import '../verification.css'

const THREE_DAYS = 3 * 24 * 60 * 60 * 1000
const dismissed = new Map<string, number>()
const key = (identity: string) => `poidem:verification-invitation:v1:${identity}`
function readDismissal(identity: string) {
  let until = dismissed.get(identity) ?? 0
  try { until = Number(localStorage.getItem(key(identity))) || until } catch { /* Memory-only fallback on this page. */ }
  const now = Date.now()
  return Number.isFinite(until) && until > now && until <= now + THREE_DAYS ? until : 0
}

export function PhotoCorrectionCard({ rows }: { rows: ModerationCase[] }) {
  const active = rows.filter(row => row.action === 'require_photo' && row.active)
  if (!active.length) return null
  return <aside className="verification-correction" aria-label="Исправление фотографии">
    <strong>Нужно исправить фотографию</strong>
    {active.map(row => <div key={row.id}><p>{row.reason}</p><p className="small-note">{row.progress}</p></div>)}
    <div className="verification-actions"><Link className="text-link" to={correctionUrl(active[0])}>Заменить фото</Link><Link className="text-link" to="/settings/moderation">Причины и повторный разбор</Link></div>
  </aside>
}

export function VerificationInvitation() {
  const { authorization, data } = useAppData()
  return authorization.status === 'verified' && data.profile?.photoId
    ? <Invitation key={`${authorization.userId}:${data.profile.photoId}`} identity={authorization.userId} photoId={data.profile.photoId} /> : null
}

function Invitation({ identity, photoId }: { identity: string; photoId: string }) {
  const { verification, admin } = useAppData()
  const load = useCallback(async () => {
    const [status, moderation] = await Promise.all([verification.verificationStatus(), admin.ownModeration()])
    return status.photo_id === photoId ? { status, moderation } : null
  }, [verification, admin, photoId])
  const resource = useResource(`${identity}:${photoId}`, load)
  useAutoRefresh(resource.refresh)
  const [until, setUntil] = useState(() => readDismissal(identity))
  useEffect(() => {
    if (!until) return
    const timer = window.setTimeout(() => setUntil(0), Math.max(0, until - Date.now()))
    return () => clearTimeout(timer)
  }, [until])
  const value = resource.data
  if (!value) return null
  const { status, moderation } = value
  const correction = moderation.items.some(row => row.action === 'require_photo' && row.active)
  if (correction) return null
  if (status.photo_verified) return null
  const pending = status.state === 'pending'
  const rejected = status.state === 'rejected'
  if (!pending && !rejected && (!status.available || until)) return null
  function dismiss() {
    const deadline = Date.now() + THREE_DAYS
    dismissed.set(identity, deadline); setUntil(deadline)
    try { localStorage.setItem(key(identity), String(deadline)) } catch { /* Never promise cross-reload persistence without storage. */ }
  }
  return <aside className="verification-invitation" aria-label="Подтверждение фотографии">
    {!pending && !rejected && <button className="verification-invitation-close" type="button" aria-label="Скрыть приглашение на три дня" onClick={dismiss}><X size={18} /></button>}
    <Camera size={20} aria-hidden="true" />
    <strong>{pending ? 'Фото на проверке' : rejected ? 'Можно отправить фото ещё раз' : 'Подтверди своё фото'}</strong>
    <p>{pending ? 'Модератор сравнит снимок с фотографией анкеты' : rejected ? status.request?.reason || 'Посмотри причину решения и попробуй переснять' : 'Так другим будет проще доверять твоей анкете'}</p>
    <Link className="text-link" to="/settings/photo-verification">{pending ? 'Посмотреть статус' : rejected ? status.available ? 'Попробовать ещё раз' : 'Посмотреть решение' : 'Подтвердить фото'}</Link>
  </aside>
}

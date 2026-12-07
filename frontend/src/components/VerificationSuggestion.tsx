import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronRight, ShieldCheck } from 'lucide-react'
import type { VerificationState } from '../api/verification'
import { useAppData } from '../state/context'
import { useAutoRefresh } from '../lib/autoRefresh'

export function VerificationSuggestion() {
  const { authorization, data } = useAppData()
  const identity = authorization.status === 'verified' ? authorization.userId : ''
  if (!identity || !data.profile?.photoId) return <Link className="settings-row" to="/settings/photo-verification"><ShieldCheck size={21} /><span><strong>Подтверждение фото</strong><small>Сначала войди и сохрани анкету с фотографией</small></span><ChevronRight size={18} /></Link>
  return <Suggestion key={`${identity}:${data.profile.photoId}`} photoId={data.profile.photoId} />
}

function Suggestion({ photoId }: { photoId: string }) {
  const { verification } = useAppData()
  const [value, setValue] = useState<VerificationState | null>(null), [error, setError] = useState(false)
  const alive = useRef(false)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const load = useCallback(async () => {
    try { const result = await verification.verificationStatus(); if (result.photo_id !== photoId) throw new Error('Фото изменилось'); if (alive.current) { setValue(result); setError(false) } }
    catch { if (alive.current) { setValue(null); setError(true) } }
  }, [verification, photoId])
  useAutoRefresh(() => void load())
  if (!value || !value.available && !value.photo_verified && value.state !== 'pending' && value.state !== 'rejected') return <Link className="settings-row" to="/settings/photo-verification"><ShieldCheck size={21} /><span><strong>Подтверждение фото</strong><small>{error ? 'Открой статус, чтобы повторить проверку доступности' : value ? 'Новый сбор пока недоступен · статусы и согласие' : 'Проверяем доступность…'}</small></span><ChevronRight size={18} /></Link>
  if (value.photo_verified) return <Link className="settings-row" to="/settings/photo-verification"><ShieldCheck size={21} /><span><strong>Фото подтверждено</strong><small>Управление согласием</small></span><ChevronRight size={18} /></Link>
  if (value.state === 'pending') return <Link className="settings-row" to="/settings/photo-verification"><ShieldCheck size={21} /><span><strong>Фото на проверке</strong><small>Посмотреть статус заявки</small></span><ChevronRight size={18} /></Link>
  return <Link className="settings-row verification-suggestion" to="/settings/photo-verification"><ShieldCheck size={21} /><span><strong>Подтверди своё фото</strong><small>Так другим будет проще доверять твоей анкете</small><span className="text-link">{value.state === 'rejected' ? 'Подтвердить фото · попробовать ещё раз' : 'Подтвердить фото'}</span></span><ChevronRight size={18} /></Link>
}

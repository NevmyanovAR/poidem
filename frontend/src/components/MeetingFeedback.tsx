import { ReputationBadges } from './ReputationBadges'
import { PositiveImpressions } from './PositiveImpressions'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useAppData } from '../state/context'
import { meetingLabels } from '../api/feedback'
import type { Experience, SurveyState } from '../api/feedback'

export function ExperienceCaption({ value, own = false }: { value?: Experience | null; own?: boolean }) {
  if (!value) return null
  if (own) return <p className="reliability-status" title="Число уникальных партнёров, с которыми встречу подтвердили оба участника" aria-label={`Подтверждённые знакомства: ${value.unique_confirmed_partners}`}>Подтверждённые знакомства · {value.unique_confirmed_partners}</p>
  return <ReputationBadges experience={value} />
}

export function OwnExperience({ hidePhoto = false }: { hidePhoto?: boolean }) {
  const { authorization } = useAppData()
  return authorization.status === 'verified' ? <OwnExperienceValue key={authorization.userId} hidePhoto={hidePhoto} /> : null
}

function OwnExperienceValue({ hidePhoto }: { hidePhoto: boolean }) {
  const { meeting, data } = useAppData()
  const [value, setValue] = useState<Experience | null>(null), [error, setError] = useState(false)
  const alive = useRef(false)
  const load = useCallback(async () => {
    try { const result = await meeting.reliability(); if (alive.current) { setValue(result); setError(false) } }
    catch { if (alive.current) setError(true) }
  }, [meeting])
  useEffect(() => {
    alive.current = true
    queueMicrotask(() => { if (alive.current) void load() })
    const visible = () => { if (document.visibilityState === 'visible') void load() }
    document.addEventListener('visibilitychange', visible)
    window.addEventListener('poidem:foreground-refresh', visible)
    return () => { alive.current = false; document.removeEventListener('visibilitychange', visible); window.removeEventListener('poidem:foreground-refresh', visible) }
  }, [load])
  return <><ReputationBadges photoVerified={!hidePhoto && data.profile?.photoVerified} experience={value} /><ExperienceCaption value={value} own />{error && <p className="small-note">Не удалось обновить подтверждения <button className="text-link" type="button" onClick={() => void load()}>Повторить</button></p>}</>
}

export function MeetingFeedback({ matchId, onSaved }: { matchId: string; onSaved?: () => void }) {
  const { authorization } = useAppData()
  return authorization.status === 'verified' ? <FeedbackPanel key={`${authorization.userId}:${matchId}`} matchId={matchId} onSaved={onSaved} /> : null
}

function FeedbackPanel({ matchId, onSaved }: { matchId: string; onSaved?: () => void }) {
  const { meeting } = useAppData()
  const [state, setState] = useState<SurveyState | null>(null), [error, setError] = useState('')
  const [editing, setEditing] = useState(false), [saving, setSaving] = useState(false)
  const [met, setMet] = useState<boolean | null>(null), [rating, setRating] = useState(''), [comment, setComment] = useState('')
  const alive = useRef(false), busy = useRef(false), turn = useRef(0)
  const previousResult = useRef<string | null>(null)
  const invalidate = useCallback(() => { turn.current++ }, [])
  const load = useCallback(async () => {
    if (busy.current) return
    const request = ++turn.current
    try {
      const result = await meeting.survey(matchId)
      if (alive.current && request === turn.current) { setState(result); setError('') }
    } catch (reason) { if (alive.current && request === turn.current) setError(reason instanceof Error ? reason.message : 'Не удалось получить результат встречи') }
  }, [matchId, meeting])
  useEffect(() => {
    alive.current = true
    queueMicrotask(() => { if (alive.current) void load() })
    const refresh = () => { if (document.visibilityState === 'visible') void load() }
    const interval = window.setInterval(refresh, 15000)
    document.addEventListener('visibilitychange', refresh)
    return () => { alive.current = false; invalidate(); window.clearInterval(interval); document.removeEventListener('visibilitychange', refresh) }
  }, [load, invalidate])
  const resultKey = state ? `${state.availability}:${state.result.result}` : null
  useEffect(() => {
    if (resultKey && previousResult.current && resultKey !== previousResult.current) onSaved?.()
    previousResult.current = resultKey
  }, [resultKey, onSaved])
  if (state?.availability === 'upcoming' || state?.availability === 'not_scheduled') return null
  const own = state?.own_answer
  const label = state?.result.result === 'insufficient'
    ? own?.submitted ? 'Ожидаем ответ второго участника' : 'Остался твой ответ'
    : state ? meetingLabels[state.result.result] : 'Загружаем ответы…'
  return <section className="meeting-feedback" aria-label="Итоги встречи">
    <h2>Итоги встречи</h2>
    <p role="status" className="meeting-result">{state?.availability === 'cancelled' ? 'Встреча отменена' : label}</p>
    {state && <>
      <p className="small-note">По ответам участников, без проверки факта встречи</p>
      <p>{own?.submitted ? 'Твой ответ сохранён' : own ? 'Твой ответ ещё не завершён' : 'Ты ещё не ответил'}</p>
      {own?.submitted && <p className="small-note">Твой ответ: {own.met ? own.rating === null ? 'Да · без оценки' : `Да · оценка ${own.rating} из 5` : 'Нет'}</p>}
      {state.availability === 'expired' && <p className="small-note">Срок изменения ответа прошёл</p>}
      {state.availability === 'unavailable' && <p className="small-note">Опрос сейчас недоступен</p>}
      {state.can_answer && own?.submitted && !editing && <button type="button" className="text-link" onClick={() => { setMet(own.met); setRating(own.rating === null ? '' : String(own.rating)); setComment(own.comment ?? ''); setEditing(true); setError('') }}>Изменить ответ</button>}
      {state.can_answer && (!own?.submitted || editing) && <form className="meeting-feedback-form" onSubmit={async event => {
        event.preventDefault()
        if (busy.current || met === null) return
        busy.current = true; setSaving(true); setError(''); const request = ++turn.current
        try {
          const result = await meeting.saveFeedback(matchId, { met, rating: met && rating ? Number(rating) : null, comment: met && rating ? comment.trim() || null : null, ...(met && rating && !own?.legacy_private ? { review_notice_version: state.review_notice_version ?? 'meeting-review-notice-v2' } : {}) })
          if (alive.current && request === turn.current) { setState(result); setEditing(false) }
        } catch (reason) { if (alive.current && request === turn.current) setError(reason instanceof Error ? reason.message : 'Не удалось сохранить ответ') }
        finally { busy.current = false; if (alive.current) setSaving(false) }
      }}>
        <div role="group" aria-label="Вы встретились?" className="plan-actions"><span>Вы встретились?</span>{[true, false].map(value => <button key={String(value)} type="button" className={`chip ${met === value ? 'selected' : ''}`} aria-pressed={met === value} disabled={saving} onClick={() => setMet(value)}>{value ? 'Да' : 'Нет'}</button>)}</div>
        {met && <><label htmlFor="meeting-rating">Твоя оценка встречи · необязательно</label><select id="meeting-rating" disabled={saving} value={rating} onChange={event => { setRating(event.target.value); if (!event.target.value) setComment('') }}><option value="">Без оценки и комментария</option>{[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>{value}</option>)}</select>{rating && <><label htmlFor="meeting-comment">Комментарий · необязательно</label><textarea id="meeting-comment" rows={3} maxLength={2000} disabled={saving} value={comment} onChange={event => setComment(event.target.value)} />{own?.legacy_private ? <p className="small-note">Прежние оценка и комментарий остаются приватными</p> : <p className="small-note">Отзывы не видны другим участникам</p>}</>}</>}
        <div className="plan-actions"><button type="submit" className="button button-outline" disabled={saving || met === null}>{saving ? 'Сохраняем…' : 'Сохранить ответ'}</button>{editing && <button className="text-link" type="button" disabled={saving} onClick={() => setEditing(false)}>Отмена</button>}</div>
      </form>}
    </>}
    {state && <PositiveImpressions matchId={matchId} resultKey={resultKey ?? ''} onSaved={onSaved} />}
    {error && <p role="alert" className="field-error">{error} <button type="button" className="text-link" disabled={saving} onClick={() => void load()}>Повторить загрузку</button></p>}
  </section>
}

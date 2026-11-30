import { useCallback, useEffect, useRef, useState } from 'react'
import { useAppData } from '../state/context'
import { useAutoRefresh } from '../lib/autoRefresh'
import { meetingDateLabel } from '../lib/date'
import type { Conditions, MeetingManagement as State, ProposalInput } from '../api/meetings'
import { Modal } from './ui'
import { RecordMenu } from './RecordMenu'
import '../meetings.css'

const labels: Record<string, string> = { cancelled: 'Встреча отменена', cannot_attend: 'Не сможет прийти', proposed: 'Предложен перенос', reschedule_accepted: 'Перенос согласован', reschedule_rejected: 'Перенос не принят' }
function Terms({ value }: { value: Conditions }) { return <p className="meeting-terms">{meetingDateLabel({ startsAt: value.starts_at, timeZone: value.time_zone })}<br />{value.place}</p> }

export function MeetingManagement({ matchId, viewerRole, onChanged }: { matchId: string; viewerRole: 'author' | 'responder'; onChanged: () => void }) {
  const { meeting, refreshPlans, refreshConnections, refreshNavigation } = useAppData()
  const [value, setValue] = useState<State | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [mode, setMode] = useState<'cancel' | 'cannot-attend' | 'propose' | 'accept' | 'decline' | null>(null)
  const [reason, setReason] = useState(''), [date, setDate] = useState(''), [name, setName] = useState(''), [address, setAddress] = useState('')
  const [preview, setPreview] = useState<ProposalInput | null>(null)
  const flight = useRef(0), mutation = useRef(false), mounted = useRef(false)
  const invalidate = useCallback(() => { flight.current++ }, [])
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; invalidate() } }, [invalidate])
  const load = useCallback(async () => {
    if (mutation.current) return
    const turn = ++flight.current
    try { const result = await meeting.meetingDetails(matchId); if (mounted.current && turn === flight.current) { setValue(result); setError('') } }
    catch (e) { if (mounted.current && turn === flight.current) setError(e instanceof Error ? e.message : 'Подробности встречи недоступны') }
  }, [meeting, matchId])
  useAutoRefresh(() => { if (!mode) void load() }, !mode, matchId)
  async function open(next: NonNullable<typeof mode>) {
    if (mutation.current) return
    mutation.current = true; setBusy(true); setError('')
    try {
      const current = await meeting.meetingDetails(matchId)
      if (!mounted.current) return
      setValue(current); setMode(next); setReason(''); setPreview(null)
      const start = new Date(current.current.starts_at)
      setDate(`${start.getFullYear()}-${String(start.getMonth()+1).padStart(2,'0')}-${String(start.getDate()).padStart(2,'0')}T${String(start.getHours()).padStart(2,'0')}:${String(start.getMinutes()).padStart(2,'0')}`)
      setName(current.current.place_name ?? ''); setAddress(current.current.place_address ?? '')
    } catch (e) { if (mounted.current) setError(e instanceof Error ? e.message : 'Не удалось открыть действие') }
    finally { mutation.current = false; if (mounted.current) setBusy(false) }
  }
  async function save() {
    if (!value || !mode || mutation.current) return
    mutation.current = true; setBusy(true); setError(''); flight.current++
    try {
      let result: State
      if (mode === 'propose') {
        if (!preview) return
        result = await meeting.proposeMeeting(matchId, preview)
      } else if (mode === 'accept' || mode === 'decline') {
        if (!value.proposal) return
        result = await meeting.decideMeeting(matchId, value.proposal.id, value.proposal.version, mode)
      } else {
        const current = await meeting.meetingDetails(matchId)
        setValue(current)
        if (mode === 'cancel' && current.remaining_seconds <= current.late_cancellation_seconds && value.remaining_seconds > value.late_cancellation_seconds) return
        result = await meeting.meetingCommand(matchId, mode, value.version, reason || undefined)
      }
      if (mounted.current) { setValue(result); setMode(null); onChanged() }
      void refreshPlans(); void refreshConnections(); void refreshNavigation()
    } catch (e) { if (mounted.current) setError(e instanceof Error ? e.message : 'Не удалось сохранить изменение') }
    finally { mutation.current = false; if (mounted.current) setBusy(false) }
  }
  const activeProposal = value?.proposal?.state === 'pending'
  const late = value && value.remaining_seconds <= value.late_cancellation_seconds
  return <section className="meeting-management" aria-label="Управление встречей">
    {value && !!value.allowed_actions.length && <div className="meeting-management-menu"><span className="small-note">Договорённость</span><RecordMenu label="Действия со встречей">{value.allowed_actions.includes('cancel') && <button disabled={busy} onClick={() => void open('cancel')}>Отказаться от встречи</button>}{value.allowed_actions.includes('cannot_attend') && <button disabled={busy} onClick={() => void open('cannot-attend')}>Не смогу прийти</button>}{value.allowed_actions.includes('propose') && <button disabled={busy} onClick={() => void open('propose')}>Предложить перенос</button>}</RecordMenu></div>}
    {value?.cancellation && <p role="status" className="small-note">Встреча отменена{value.cancellation.kind === 'late' ? ' незадолго до начала' : ''}. Чат и история сохранены</p>}
    {value?.proposal?.state === 'expired' && <p role="status" className="small-note">Срок предложения переноса истёк. Действуют прежние условия</p>}
    {value?.proposal?.state === 'rejected' && <p role="status" className="small-note">Предложение переноса не принято. Действуют прежние условия</p>}
    {value?.proposal?.state === 'accepted' && <p role="status" className="small-note">Перенос согласован — новые дата и место показаны в плане</p>}
    {activeProposal && value.proposal && <div className="meeting-proposal"><strong>{value.proposal.actor_side === viewerRole ? 'Твоё предложение переноса' : 'Участник предлагает перенос'}</strong><div className="meeting-comparison"><div><span className="eyebrow">Сейчас</span><Terms value={value.proposal.previous} /></div><div><span className="eyebrow">Предложено</span><Terms value={value.proposal.proposed} /></div></div><p className="small-note">До согласия действуют прежние условия · Ответ до {new Date(value.proposal.expires_at).toLocaleString('ru-RU')}</p>{value.allowed_actions.includes('accept_proposal') && <div className="plan-actions"><button className="button button-outline" disabled={busy} onClick={() => void open('accept')}>Принять перенос</button><button className="text-link" disabled={busy} onClick={() => void open('decline')}>Отклонить перенос</button></div>}</div>}
    {value && !!value.events.length && <details className="meeting-history"><summary>История договорённости</summary>{value.events.map(e => <div className="meeting-history-entry" key={e.id}><strong>{labels[e.kind] ?? 'Условия обновлены'}</strong> · {e.actor_side === viewerRole ? 'Ты' : 'Другой участник'}<br /><small>{new Date(e.created_at).toLocaleString('ru-RU')}</small>{e.details.previous && <Terms value={e.details.previous} />}{e.details.proposed && <Terms value={e.details.proposed} />}</div>)}{value.next_cursor && <button className="text-link" disabled={busy} onClick={async () => { setBusy(true); try { const next = await meeting.meetingDetails(matchId, value.next_cursor!); setValue(current => current ? { ...next, events: [...current.events, ...next.events] } : next) } catch (e) { setError(e instanceof Error ? e.message : 'Не удалось загрузить историю') } finally { setBusy(false) } }}>Показать ещё</button>}</details>}
    {error && !mode && <p role="alert" className="field-error">{error} <button className="text-link" onClick={() => void load()}>Повторить</button></p>}
    {mode && value && <Modal decoration={false} title={mode === 'cancel' ? 'Отказаться от встречи?' : mode === 'cannot-attend' ? 'Сообщить, что не сможешь прийти?' : mode === 'propose' ? 'Предложить перенос' : mode === 'accept' ? 'Принять перенос?' : 'Отклонить перенос?'} closeLabel="Назад" onClose={() => { if (!busy) setMode(null) }}>
      {mode === 'propose' ? <form className="meeting-transfer-form" onSubmit={event => {
        event.preventDefault()
        if (preview) { void save(); return }
        const start = new Date(date), [day, time] = date.split('T')
        if (!day || !time || !Number.isFinite(start.getTime()) || start.getHours() !== Number(time.split(':')[0]) || start.getMinutes() !== Number(time.split(':')[1])) { setError('Проверь местные дату и время'); return }
        setError(''); setPreview({ expected_version: value.version, starts_at: start.toISOString(), time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone, place_name: name.trim(), place_address: address.trim() })
      }}>
        {preview ? <><div className="meeting-comparison"><div><span className="eyebrow">Сейчас</span><Terms value={value.current} /></div><div><span className="eyebrow">Предложено</span><Terms value={{ ...preview, place: `${preview.place_name} · ${preview.place_address}` }} /></div></div><p className="small-note">Новые условия начнут действовать только после согласия второго участника</p><button type="button" className="text-link" disabled={busy} onClick={() => setPreview(null)}>Изменить предложение</button></> : <><label className="field">Новые дата и время<input type="datetime-local" required value={date} onChange={e => setDate(e.target.value)} /></label><label className="field">Название места<input required maxLength={160} value={name} onChange={e => setName(e.target.value)} /></label><label className="field">Адрес<input required maxLength={300} value={address} onChange={e => setAddress(e.target.value)} /></label><p className="small-note">Часовой пояс: {Intl.DateTimeFormat().resolvedOptions().timeZone}</p></>}
        <button className="button button-primary" disabled={busy}>{busy ? 'Отправляем…' : preview ? 'Отправить предложение' : 'Сравнить условия'}</button>
      </form> : <>
        {(mode === 'cancel' || mode === 'cannot-attend') ? <>
          {mode === 'cancel' ? <><p>Договорённость будет отменена для обоих. Новую пару по этому плану выбрать нельзя. Чат и история сохранятся; дневная квота не возвращается</p><p className="small-note">По данным сервера осталось {value.remaining_seconds >= 60 ? `${Math.floor(value.remaining_seconds / 60)} мин ${value.remaining_seconds % 60} сек` : value.remaining_seconds ? `${value.remaining_seconds} сек` : 'меньше секунды'}</p>{late && <p className="meeting-late-warning">До встречи осталось совсем немного времени. Другой участник уже может быть в дороге. Мы сразу сообщим ему об отмене</p>}<p className="small-note">Уведомление будет отправлено, если оно разрешено настройками и блокировками</p></> : <p>Участник получит сообщение. Это твоё предупреждение, а не установленный факт неявки. Ответы опроса и репутация не изменятся автоматически</p>}
          <label className="field">Причина · необязательно<select value={reason} disabled={busy} onChange={e => setReason(e.target.value)}><option value="">Не указывать</option><option value="plans_changed">Изменились планы</option><option value="health">Самочувствие</option><option value="cannot_attend">Не получается прийти</option><option value="other">Другое</option></select></label>
        </> : <>{value.proposal && <div className="meeting-comparison"><div><span className="eyebrow">Сейчас</span><Terms value={value.proposal.previous} /></div><div><span className="eyebrow">Предложено</span><Terms value={value.proposal.proposed} /></div></div>}<p>{mode === 'accept' ? 'Новые условия заменят действующие у обоих участников' : 'Действующие дата и место останутся прежними'}</p></>}
        <button className="button button-primary" disabled={busy} onClick={() => void save()}>{busy ? 'Сохраняем…' : mode === 'cancel' ? 'Подтвердить отмену' : mode === 'cannot-attend' ? 'Сообщить участнику' : mode === 'accept' ? 'Подтвердить перенос' : 'Отклонить предложение'}</button>
      </>}{error && <p role="alert" className="field-error">{error}</p>}
    </Modal>}
  </section>
}

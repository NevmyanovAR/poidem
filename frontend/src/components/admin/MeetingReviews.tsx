import { DecisionReason } from './DecisionReason'
import { useTaskPanel, type TaskPanel } from './taskPanel'
import { ReasonHint } from '../ReasonHint'
import { useCallback, useId, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useAppData } from '../../state/context'
import type { ReviewDetail, ReviewSummary } from '../../api/reviews'
import { meetingLabels } from '../../api/feedback'
import { meetingDateLabel } from '../../lib/date'
import { useAutoRefresh } from '../../lib/autoRefresh'
import { Modal } from '../ui'
import { DetailDrawer } from './DetailDrawer'
import { stamp, useResource } from './common'
import { Failure } from './States'

export function MeetingReviews({ task, initialUser = '' }: { task?: TaskPanel; initialUser?: string } = {}) {
  const embedded = !!task
  const navigate = useNavigate()
  const { admin } = useAppData()
  const [filters, setFilters] = useState<Record<string, string>>(initialUser ? { user: initialUser } : {}), [draft, setDraft] = useState<Record<string, string>>(initialUser ? { user: initialUser } : {}), [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<ReviewSummary | null>(null), [detail, setDetail] = useState<ReviewDetail | null>(null)
  const [trigger, setTrigger] = useState<HTMLElement | null>(null), [error, setError] = useState(''), [loading, setLoading] = useState(false), [busy, setBusy] = useState(false)
  const [note, setNote] = useState(''), [attention, setAttention] = useState(false), [confirm, setConfirm] = useState(false)
  const generation = useRef(0), formId = useId()
  const load = useCallback(() => embedded ? Promise.resolve({ items: [], total: 0, next_offset: null }) : admin.meetingReviews(filters, offset), [admin, filters, offset, embedded])
  const resource = useResource(JSON.stringify([filters, offset]), load)
  useAutoRefresh(resource.refresh, !selected && !busy)
  function close() { task?.onClose(); generation.current++; setSelected(null); setDetail(null); setError(''); setLoading(false) }
  async function open(row: ReviewSummary, source?: HTMLElement) {
    const turn = ++generation.current
    if (!selected) setTrigger(source ?? null)
    setSelected(row); setDetail(null); setError(''); setLoading(true)
    try { const value = await admin.meetingReview(row.survey_id, row.side); if (generation.current === turn) { setDetail(value); setNote(value.note ?? ''); setAttention(value.attention) } }
    catch (e) { if (generation.current === turn) setError(e instanceof Error ? e.message : 'Отзыв недоступен') }
    finally { if (generation.current === turn) setLoading(false) }
  }
  useTaskPanel(task, id => { const [survey_id, side] = id.split(':'); return open({ survey_id, side } as ReviewSummary) }, busy)
  async function save() {
    if (!detail || busy) return
    setBusy(true); setError('')
    try { const value = await admin.meetingReviewNote(detail, attention, note); setDetail(value); setConfirm(false); resource.refresh(); task?.onResolved() }
    catch (e) { setError(e instanceof Error ? e.message : 'Не удалось сохранить пометку') }
    finally { setBusy(false) }
  }
  const field = (key: string, value: string) => setDraft(current => ({ ...current, [key]: value }))
  return <section className="admin-panel"><h2>Отзывы о встречах</h2><p className="admin-method">Новые оценки по текущим правилам доступа. Старые приватные отзывы и отдельные положительные впечатления сюда не включаются. Низкая оценка не устанавливает нарушение</p>
    <form className="admin-directory-filters" onSubmit={e => { e.preventDefault(); setFilters(draft); setOffset(0) }}>
      <label>Оценка<select value={draft.rating ?? ''} onChange={e => field('rating', e.target.value)}><option value="">Любая</option>{[1,2,3,4,5].map(n => <option key={n} value={n}>{n}</option>)}</select></label>
      <label>Комментарий<select value={draft.has_comment ?? ''} onChange={e => field('has_comment', e.target.value)}><option value="">Любой</option><option value="true">Есть</option><option value="false">Нет</option></select></label>
      <label>Отзывы с<input type="date" value={draft.since ?? ''} onChange={e => field('since', e.target.value)} /></label><label>По<input type="date" value={draft.until ?? ''} onChange={e => field('until', e.target.value)} /></label>
      <label>Пользователь<input value={draft.user ?? ''} placeholder="UUID участника" maxLength={36} onChange={e => field('user', e.target.value)} /></label>
      <label>Жалобы<select value={draft.has_report ?? ''} onChange={e => field('has_report', e.target.value)}><option value="">Любые</option><option value="true">Есть связанные</option><option value="false">Нет связанных</option></select></label>
      <label>Встреча<select value={draft.meeting_state ?? ''} onChange={e => field('meeting_state', e.target.value)}><option value="">Любая</option><option value="active">Предстоит</option><option value="started">Время наступило</option><option value="cancelled">Отменена</option></select></label>
      <label>Подтверждение встречи<select value={draft.outcome ?? ''} onChange={e => field('outcome', e.target.value)}><option value="">Любое</option>{Object.entries(meetingLabels).map(([key, value]) => <option key={key} value={key}>{value}</option>)}</select></label>
      <label>Пометка<select value={draft.attention ?? ''} onChange={e => field('attention', e.target.value)}><option value="">Любая</option><option value="true">Требует внимания</option><option value="false">Без пометки</option></select></label><button className="button button-outline">Найти отзывы</button>
    </form><p className="admin-method">Период отправки отзыва — UTC</p>
    {resource.error && <Failure error={resource.error} retry={resource.refresh} />}{resource.loading && !resource.data && <p role="status">Загружаем отзывы…</p>}
    {resource.data && <><p>Найдено: {resource.data.total}</p>{!resource.data.items.length && <p>Отзывов с такими условиями нет</p>}<div className="admin-list">{resource.data.items.map(row => <article className="admin-panel" key={`${row.survey_id}:${row.side}`}><div className="admin-panel-heading"><strong>{row.author.name} → {row.subject.name}</strong><span className="small-note">Оценка {row.rating} / 5{row.attention ? ' · Требует внимания' : ''}</span></div><p>{row.plan_title}</p><p className="small-note">Встреча: {meetingDateLabel({ startsAt: row.meeting_starts_at, timeZone: row.time_zone })}<br />Отзыв: {stamp(row.submitted_at)} · {meetingLabels[row.result.result]}{row.meeting_cancelled ? ' · Договорённость отменена' : ''}</p><button className="text-link" onClick={e => void open(row, e.currentTarget)}>Открыть отзыв</button></article>)}</div><div className="admin-pagination"><button className="button button-outline" disabled={offset === 0 || resource.loading} onClick={() => setOffset(Math.max(0, offset - 25))}>Назад</button><span>Страница {Math.floor(offset / 25) + 1}</span><button className="button button-outline" disabled={resource.data.next_offset === null || resource.loading} onClick={() => setOffset(resource.data!.next_offset!)}>Далее</button></div></>}
    {selected && <DetailDrawer title="Отзыв о встрече" status={detail?.attention ? 'Требует внимания' : 'Без пометки'} selectionKey={`${selected.survey_id}:${selected.side}`} returnFocus={trigger} busy={busy} closeLabel="Закрыть отзыв" onClose={close} actions={<>{task?.nextAction}{!task?.completed && detail && <><ReasonHint value={note} note /><button type="submit" form={formId} className="button button-outline" disabled={busy || note.trim().length < 3 || note.trim() === (detail.note ?? '') && attention === detail.attention}>Сохранить пометку</button><button className="text-link" disabled={busy} onClick={() => { const filter = { user: detail.subject.id }; if (embedded) { navigate(`/admin?section=moderation&review_user=${detail.subject.id}`); return }; setDraft(filter); setFilters(filter); setOffset(0); close() }}>Отзывы об этом участнике</button>{detail.reports.length > 0 && <Link className="text-link" to={`/admin?section=moderation&report=${detail.reports[0].id}`}>Связанные жалобы · {detail.reports.length}</Link>}</>}</>}>
      {loading && <p role="status">Загружаем отзыв…</p>}{error && <p role="alert" className="field-error">{error}{!loading && !detail && <button className="text-link" onClick={() => void open(selected)}>Повторить</button>}</p>}
      {detail && <><h3>{detail.author.name} → {detail.subject.name}</h3><p>Оценка {detail.rating} из 5</p>{detail.comment ? <blockquote className="admin-review-comment">{detail.comment}</blockquote> : <p className="small-note">Без комментария</p>}<p className="small-note">Отправлен: {stamp(detail.submitted_at)}<br />Условия доступа: {detail.consent_version} · {stamp(detail.consented_at)}</p>
        <details className="admin-panel" open><summary>Связанная встреча</summary><h3>{detail.plan_title}</h3><p>{meetingDateLabel({ startsAt: detail.meeting_starts_at, timeZone: detail.time_zone })}<br />{detail.place}</p><p>{meetingLabels[detail.result.result]}{detail.meeting_cancelled ? ' · Договорённость отменена' : ''}</p><p className="admin-method">Самоотчёты и отмена не устанавливают нарушение или виновного</p>{detail.meeting_events.map(e => <p key={e.id ?? `${e.kind}:${e.created_at}`} className="small-note">{e.kind === 'cancelled' ? 'Отмена договорённости' : e.kind === 'cannot_attend' ? 'Участник сообщил, что не сможет прийти' : 'Изменение условий встречи'} · {stamp(e.created_at)}</p>)}</details>
        <form id={formId} className="admin-editor-fields" onSubmit={e => { e.preventDefault(); if (note.trim().length >= 3) setConfirm(true) }}><DecisionReason kind="review" disabled={busy} onChange={setNote} /><label className="verification-agree"><input type="checkbox" checked={attention} disabled={busy} onChange={e => setAttention(e.target.checked)} />Требует внимания</label><label>Внутренний комментарий или решение<textarea required minLength={3} maxLength={1000} value={note} disabled={busy} onChange={e => setNote(e.target.value)} /></label><p className="admin-method">Пометка сохраняется в аудите. Исходный отзыв не меняется; санкции не назначаются</p></form>
        {!!detail.reports.length && <details className="admin-panel"><summary>Связанные жалобы</summary>{detail.reports.map((r,i) => <p key={r.id}><Link className="text-link" to={`/admin?section=moderation&report=${r.id}`}>Жалоба {i + 1} · {r.state === 'pending' ? 'Новая' : 'Рассмотрена'}</Link></p>)}{detail.report_decisions?.map((d,i) => <p key={i}><strong>{d.action === 'hide_plan' ? 'План скрыт' : 'Жалоба признана необоснованной'}</strong><br />{d.reason}<br /><small>{stamp(d.decided_at)}</small></p>)}</details>}
        {!!detail.notes.length && <details className="admin-panel"><summary>История пометок</summary>{detail.notes.map((n,i) => <p key={i}>{n.text}<br /><small>{stamp(n.created_at)}</small></p>)}</details>}
      </>}
    </DetailDrawer>}
    {confirm && <Modal title="Сохранить пометку к отзыву?" decoration={false} closeLabel="Назад" onClose={() => { if (!busy) setConfirm(false) }}><p>{attention ? 'Требует внимания' : 'Без пометки'}</p><p>{note}</p><button className="button button-outline" disabled={busy} onClick={() => void save()}>{busy ? 'Сохраняем…' : 'Подтвердить пометку'}</button>{error && <p role="alert">{error}</p>}</Modal>}
  </section>
}

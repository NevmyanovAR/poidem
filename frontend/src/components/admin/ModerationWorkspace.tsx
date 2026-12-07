import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useAppData } from '../../state/context'
import { reportReasons, type ReportReason } from '../../api/safety'
import { taskLabels, taskStates, type ModerationPage, type ModerationTask, type TaskKind } from '../../api/moderation'
import { AdminModeration } from '../../pages/AdminModeration'
import { PhotoVerificationQueue } from './PhotoVerificationQueue'
import { PlacesPanel, CataloguePanel } from './Places'
import { MeetingReviews } from './MeetingReviews'
import { ErasureQueue } from './ErasureQueue'
import { ModerationParticipant } from './ModerationParticipant'
import { DetailDrawer } from './DetailDrawer'
import { EmbeddedDetails, type TaskPanel } from './taskPanel'
import { useAutoRefresh } from '../../lib/autoRefresh'

const objectKeys = ['report', 'photo', 'verification', 'place', 'check', 'review', 'side', 'erasure', 'request', 'participant', 'case', 'plan_context']
function requested(params: URLSearchParams): Pick<ModerationTask, 'kind' | 'id'> | null {
  if (params.get('participant')) return { kind: 'cases', id: `user:${params.get('participant')}` }
  if (params.get('case')) return { kind: 'cases', id: params.get('case')! }
  if (params.get('report')) return { kind: 'reports', id: params.get('report')! }
  if (params.get('photo') || params.get('verification')) return { kind: 'photos', id: (params.get('photo') || params.get('verification'))! }
  if (params.get('place') || params.get('check')) return { kind: 'places', id: (params.get('place') || params.get('check'))! }
  if (params.get('review')) return { kind: 'reviews', id: `${params.get('review')}:${params.get('side') || 'author'}` }
  if (params.get('erasure') || params.get('request')) return { kind: 'erasures', id: (params.get('erasure') || params.get('request'))! }
  return null
}

export function ModerationWorkspace() {
  const { admin } = useAppData()
  const [params, setParams] = useSearchParams()
  const initialKind = params.get('kind') || ({ photos: 'photos', reviews: 'reviews', places: 'places', erasure: 'erasures' }[params.get('tab') || params.get('section') || ''] ?? 'all')
  const kind = initialKind, state = params.get('state') || 'actionable'
  const [page, setPage] = useState<ModerationPage | null>(null)
  const [items, setItems] = useState<ModerationTask[]>([]), [loading, setLoading] = useState(false), [error, setError] = useState('')
  const [selected, setSelected] = useState<Pick<ModerationTask, 'id' | 'kind'> | null>(() => requested(params))
  const [completed, setCompleted] = useState(false), [busy, setBusy] = useState(false), [nextBusy, setNextBusy] = useState(false)
  const [trigger, setTrigger] = useState<HTMLElement | null>(null)
  const turn = useRef(0), depth = useRef(1)
  const resolvedTasks = useRef(new Set<string>())
  const changed = useRef(false)
  const requestedKey = JSON.stringify(requested(params))
  useEffect(() => {
    let active = true
    queueMicrotask(() => { if (active) { setSelected(JSON.parse(requestedKey)); setCompleted(false) } })
    return () => { active = false }
  }, [requestedKey])
  const load = useCallback(async (cursor?: string) => {
    const generation = ++turn.current; setLoading(true); setError('')
    try {
      let value = await admin.moderationQueue(kind, state, cursor)
      const refreshed = [...value.items]
      if (!cursor) for (let index = 1; index < depth.current && value.next_cursor; index++) { value = await admin.moderationQueue(kind, state, value.next_cursor); refreshed.push(...value.items) }
      if (generation === turn.current) {
        setPage(value)
        if (cursor) depth.current++
        const y = window.scrollY
        setItems(old => cursor ? [...old, ...value.items.filter(row => !old.some(item => item.kind === row.kind && item.id === row.id))] : refreshed)
        requestAnimationFrame(() => { if (!cursor) window.scrollTo({ top: y, behavior: 'instant' }) })
      }
    } catch (reason) { if (generation === turn.current) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить очередь') }
    finally { if (generation === turn.current) setLoading(false) }
  }, [admin, kind, state])
  useEffect(() => { let active = true; queueMicrotask(() => { if (active) { depth.current = 1; void load() } }); return () => { active = false } }, [load])
  useAutoRefresh(() => { if (!loading) void load() }, !selected)
  function close() {
    setSelected(null); setCompleted(false); setBusy(false); if (changed.current) { changed.current = false; void load() }
    if (requested(params)) { const value = new URLSearchParams(params); objectKeys.forEach(key => value.delete(key)); setParams(value, { replace: true }) }
    // Keep loaded pages and scroll; mark counts stale by an explicit refresh after a decision.
  }
  async function next() {
    if (!selected || nextBusy) return
    setNextBusy(true); setError('')
    try {
      let value = await admin.moderationQueue(kind, state)
      let candidate = value.items.find(item => (item.id !== selected.id || item.kind !== selected.kind) && !resolvedTasks.current.has(`${item.kind}:${item.id}`))
      while (!candidate && value.next_cursor) {
        value = await admin.moderationQueue(kind, state, value.next_cursor)
        candidate = value.items.find(item => (item.id !== selected.id || item.kind !== selected.kind) && !resolvedTasks.current.has(`${item.kind}:${item.id}`))
      }
      if (candidate) { setCompleted(false); setSelected(candidate) }
      else { close() }
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Не удалось открыть следующую задачу') }
    finally { setNextBusy(false) }
  }
  function resolved() {
    changed.current = true
    if (selected) resolvedTasks.current.add(`${selected.kind}:${selected.id}`)
    setCompleted(true)
    // Preserve all already loaded rows and the trigger until the drawer closes.
    // The next task is always selected using a fresh server-ordered queue.
  }
  function filter(key: 'kind' | 'state', value: string) {
    const query = new URLSearchParams(params); objectKeys.forEach(key => query.delete(key)); query.delete('tab')
    query.set('section', 'moderation'); query.set(key, value); setParams(query, { replace: true })
  }
  const nextAction = completed && <><p className="small-note" role="status">Действие сохранено</p><button className="button button-primary" disabled={nextBusy} onClick={() => void next()}>{nextBusy ? 'Загружаем…' : 'Следующая задача'}</button>{error && <p className="field-error" role="alert">{error}</p>}</>
  const task: TaskPanel | undefined = selected ? { id: selected.id, completed, trigger, nextAction, onClose: close, onResolved: resolved, onBusy: setBusy } : undefined
  if ((params.get('user') || params.get('plan')) && !requested(params)) return <><button className="text-link" onClick={() => setParams({ section: 'moderation' })}>К общей очереди</button><AdminModeration /></>
  if (params.get('review_user') && !requested(params)) return <><button className="text-link" onClick={() => setParams({ section: 'moderation', kind: 'reviews' })}>К общей очереди</button><MeetingReviews initialUser={params.get('review_user')!} /></>
  return <section className="moderation-workspace">
    <div className="admin-directory-filters"><label>Тип задачи<select value={kind} onChange={event => filter('kind', event.target.value)}><option value="all">Все типы</option>{Object.entries(taskLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label>Состояние<select value={state} onChange={event => filter('state', event.target.value)}><option value="actionable">Требуют решения</option><option value="all">Все состояния</option><option value="history">Завершённые и неактивные</option>{Object.entries(taskStates).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><button className="button button-outline" disabled={loading} onClick={() => void load()}>Обновить очередь</button></div>
    {page && <><p role="status">Задач: {page.total}</p><div className="moderation-counts">{Object.entries(taskLabels).map(([key, label]) => <span key={key}>{label} · {page.counts[key as TaskKind]}</span>)}</div></>}
    {kind === 'reviews' && state === 'actionable' && <p className="small-note">Здесь отзывы с пометкой «Требует внимания». <button className="text-link" onClick={() => filter('state', 'all')}>Показать все доступные отзывы</button></p>}
    {error && !selected && <p className="field-error" role="alert">{error}</p>}
    <div className="admin-list" aria-label="Общая очередь модерации">{items.map(item => <article className="admin-panel" key={`${item.kind}:${item.id}`}><p className="small-note">{taskLabels[item.kind]} · {taskStates[item.state] || item.state}{item.urgent && <strong className="moderation-urgent"> · Срочно</strong>}</p><h3>{item.kind === 'reports' ? reportReasons[item.title as ReportReason] || item.title : item.title}</h3>{item.context && <p className="small-note">{item.kind === "reports" ? "Участник сейчас: " : "Место: "}{item.context}</p>}<p className="small-note">Ожидание: {item.waiting_minutes < 60 ? `${item.waiting_minutes} мин` : `${Math.floor(item.waiting_minutes / 60)} ч ${item.waiting_minutes % 60} мин`} · {new Date(item.created_at).toLocaleString('ru-RU')}</p><button className="button button-outline" onClick={event => { setTrigger(event.currentTarget); setCompleted(false); setSelected(item) }}>Открыть задачу</button></article>)}</div>
    {loading && <p role="status">Загружаем очередь…</p>}{!loading && !items.length && !error && <p>Задач с такими фильтрами нет</p>}
    {page?.next_cursor && <button className="button button-outline" disabled={loading} onClick={() => void load(page.next_cursor!)}>Показать ещё задачи</button>}
    {kind === 'reviews' && <details className="admin-panel"><summary>Подробный поиск отзывов</summary><MeetingReviews /></details>}
    {kind === 'reports' && <details className="admin-panel"><summary>Подробный поиск жалоб</summary><AdminModeration followLink={false} /></details>}
    <details className="admin-panel"><summary>Сохранённый каталог мест</summary><p className="small-note">Вспомогательный каталог. Проверка места не является условием публикации плана</p><CataloguePanel /></details>
    {selected && <DetailDrawer title={taskLabels[selected.kind]} selectionKey={`${selected.kind}:${selected.id}`} className="moderation-task-drawer" busy={busy || nextBusy} returnFocus={trigger} closeLabel="К очереди" onClose={close}><EmbeddedDetails.Provider value={true}><div className="moderation-task-panel">{selected.kind === 'reports' ? <AdminModeration task={task} /> : selected.kind === 'photos' ? <PhotoVerificationQueue task={task} /> : selected.kind === 'places' ? <PlacesPanel task={task} /> : selected.kind === 'reviews' ? <MeetingReviews task={task} /> : selected.kind === 'cases' ? <ModerationParticipant key={params.get("plan_context") ?? "participant"} task={task} /> : <ErasureQueue task={task} />}</div></EmbeddedDetails.Provider></DetailDrawer>}
  </section>
}

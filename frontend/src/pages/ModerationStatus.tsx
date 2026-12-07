import { useCallback, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { ChevronRight, CircleAlert } from 'lucide-react'
import { useAppData } from '../state/context'
import { useAutoRefresh } from '../lib/autoRefresh'
import { useResource } from '../components/admin/common'
import { resolutionActions, type ModerationCase, type Resolution } from '../api/moderationActions'
import { caseState, caseTitle, correctionLabel, correctionUrl, stateLabels, waiting } from '../lib/moderationPresentation'
import { Modal } from '../components/ui'
import '../moderation-ui.css'

export function ModerationNotice() {
  const { authorization } = useAppData()
  const { pathname } = useLocation()
  const hidden = pathname === '/profile' || pathname.startsWith('/settings') || pathname.endsWith('/chat') || pathname === '/create' || pathname.includes('/edit')
  return authorization.status === 'verified' && !hidden ? <Notice key={authorization.userId} /> : null
}
function Notice() {
  const { admin } = useAppData()
  const load = useCallback(() => admin.ownModeration(), [admin])
  const resource = useResource('own-moderation-notice', load)
  useAutoRefresh(resource.refresh)
  const data = resource.data, active = data?.items.filter(row => row.active) ?? []
  if (!data || !data.restricted && !active.length) return null
  const repair = active.filter(row => row.action === 'require_profile' || row.action === 'require_photo')
  const priority = active.find(row => row.action === 'permanent_block') ?? active.find(row => row.action === 'temporary_block')
  const title = priority ? stateLabels[caseState(priority)] : repair.length > 1 ? `В анкете нужно исправить ${repair.length} пункта` : repair.length ? caseTitle(repair[0]) : data.restricted ? 'Действия аккаунта ограничены' : active.some(row => row.action === 'hide_plan') ? 'Есть решение по плану' : 'Предупреждение модерации'
  return <Link className="moderation-notice" to="/settings/moderation"><CircleAlert size={23} aria-hidden="true" /><span><strong>{title}</strong><small>{data.restricted ? 'Публикации, отклики и сообщения временно недоступны' : 'Посмотри причину и доступные следующие шаги'}</small><em>{repair.some(row => !waiting(row)) ? 'Посмотреть и исправить' : 'Открыть решение'}</em></span><ChevronRight size={20} aria-hidden="true" /></Link>
}
export function PhotoSteps({ row }: { row: ModerationCase }) {
  const state = caseState(row), index = state === 'photo_replace' ? 0 : state === 'photo_verify' ? 1 : 2
  return <ol className="moderation-steps" aria-label="Шаги исправления фото">{['Заменить фото', 'Подтвердить', 'Решение'].map((text, i) => <li key={text} aria-current={i === index ? 'step' : undefined}>{i < index ? '✓ ' : String(i + 1) + '. '}{text}</li>)}</ol>
}
export function ModerationStatus() {
  const { admin, verification, authorization } = useAppData()
  const load = useCallback(() => admin.ownModeration(), [admin])
  const resource = useResource(authorization.status === 'verified' ? authorization.userId : 'unverified', load)
  const photoLoad = useCallback(() => verification.verificationStatus(), [verification])
  const photo = useResource(authorization.status === 'verified' ? authorization.userId : 'unverified', photoLoad)
  const [selected, setSelected] = useState<{ row: ModerationCase; action: Resolution } | null>(null), [message, setMessage] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const command = useRef(crypto.randomUUID()), flight = useRef(false)
  useAutoRefresh(resource.refresh, !selected && authorization.status === 'verified')
  useAutoRefresh(photo.refresh, !selected && authorization.status === 'verified')
  const active = resource.data?.items.filter(row => row.active) ?? [], history = resource.data?.items.filter(row => !row.active) ?? []
  const repairable = !active.some(row => row.action === 'permanent_block') && active.some(row => row.action === 'require_profile' || row.action === 'require_photo')
  function choose(row: ModerationCase, action: Resolution) { setSelected({ row, action }); setMessage(action === 'submit_correction' ? 'Исправления анкеты сохранены' : ''); setError(''); command.current = crypto.randomUUID() }
  async function send() {
    if (!selected || flight.current || message.trim().length < 3) return
    flight.current = true; setBusy(true); setError('')
    try { const common = { command_id: command.current, expected_version: selected.row.version, reason: message.trim() }; if (selected.row.id === 'legacy') await admin.requestLegacyReview(common); else await admin.requestModerationReview(selected.row.id, { ...common, action: selected.action }); setSelected(null); resource.refresh() }
    catch (e) { setError(e instanceof Error ? e.message : 'Не удалось отправить запрос') }
    finally { flight.current = false; setBusy(false) }
  }
  const events = (row: ModerationCase) => <details><summary>История решения · {row.history.length}</summary>{row.history.map((event, index) => <p key={index}><strong>{resolutionActions[event.action as keyof typeof resolutionActions] ?? (event.action === row.action ? row.label : event.action)}</strong><br />{event.reason}<br /><small>{new Date(event.at).toLocaleString('ru-RU')}</small></p>)}</details>
  function card(row: ModerationCase) {
    const state = caseState(row)
    return <article className="moderation-card" key={row.id} aria-label={caseTitle(row)}><span className="moderation-status-tag">{waiting(row) ? 'На рассмотрении' : row.action === 'warning' ? 'Без ограничения доступа' : 'Действующее решение'}</span><h2>{caseTitle(row)}</h2><p>{row.reason}</p>
      {row.action === 'require_photo' && <PhotoSteps row={row} />}
      {state === 'profile_edit' && <><p>Измени указанное в причине поле и сохрани анкету.</p><Link className="button button-primary" to={correctionUrl(row)}>{correctionLabel(row)}</Link></>}
      {state === 'profile_saved' && <><p>Теперь передай сохранённые изменения модератору.</p><button className="button button-primary" onClick={() => choose(row, 'submit_correction')}>Отправить исправления</button><p><Link className="text-link" to={correctionUrl(row)}>Посмотреть анкету</Link></p></>}
      {state === 'photo_replace' && <><p>Сохрани новое основное фото, затем подтверди его через камеру.</p><Link className="button button-primary" to={correctionUrl(row)}>Заменить фото</Link></>}
      {state === 'photo_verify' && <>{photo.data?.available ? <><p>Новое фото сохранено. Отправь проверочный снимок через камеру.</p><Link className="button button-primary" to="/settings/photo-verification">Подтвердить новое фото</Link></> : <><p>Новый сбор снимков сейчас недоступен. Статус и повторный разбор остаются доступны.</p><Link className="text-link" to="/settings/photo-verification">Открыть статус проверки</Link></>}</>}
      {waiting(row) && <p>Следующий шаг — у модератора. Повторно отправлять заявку не нужно.</p>}
      {state === 'hide_plan' && <><p>{row.plan_title ? `План «${row.plan_title}» скрыт из каталога.` : "План недоступен в каталоге."} Условия изменения указаны в решении.</p>{row.plan_id && <Link className="text-link" to={'/plans?tab=own&plan=' + row.plan_id}>Посмотреть план</Link>}</>}
      {row.expires_at && <p className="small-note">До {new Date(row.expires_at).toLocaleString('ru-RU', { timeZoneName: 'short' })}</p>}
      {!waiting(row) && (row.can_request_review ?? !row.review_requested) && <details><summary>Не получается исправить или не согласен?</summary><p>Опиши ситуацию. Это запрос повторного разбора, а не отправка исправлений.</p><button className="text-link" onClick={() => choose(row, 'request_review')}>Запросить повторный разбор</button></details>}{events(row)}</article>
  }
  return <section className="settings-page moderation-ui"><Link className="back-link" to="/settings">К настройкам</Link><h1>{repairable ? 'Вернуть доступ' : 'Решения по аккаунту'}</h1>{resource.loading && !resource.data && <p role="status">Загружаем…</p>}{resource.error && <p role="alert">{resource.error}<button className="text-link" onClick={resource.refresh}>Повторить</button></p>}
    {resource.data && !active.length && !resource.data.restricted && <p>Действующих ограничений нет.</p>}

    {resource.data?.legacy_account_restricted && <article className="moderation-card"><h2>Прежнее ограничение аккаунта</h2><p>У прежнего флага блокировки нет сохранённой причины и срока.</p>{!active.some(row => row.action === 'legacy_review' && row.review_requested) && <button className="button button-outline" onClick={() => choose({ id:'legacy',case_id:'',action:'legacy_review',label:'',reason:'',created_at:'',expires_at:null,version:resource.data!.user_version ?? 1,case_version:1,active:true,lifted:false,progress:'',next_actor:'',review_requested:false,plan_id:null,history:[] }, 'request_review')}>Запросить разбор</button>}</article>}
    {active.map(card)}
    {resource.data?.restricted && <details><summary>Что сейчас доступно?</summary><p>Публикации, новые отклики, принятие откликов и сообщения недоступны. Можно исправить анкету, отменить предстоящую встречу или подать заявку на удаление аккаунта.</p>{active.length > 1 && <p>Каждое ограничение снимается отдельно. Исправление одного не отменяет остальные.</p>}</details>}
    {!!history.length && <details className="moderation-history"><summary>Завершённые решения · {history.length}</summary>{history.map(row => <article className="moderation-card" key={row.id}><h2>{stateLabels[caseState(row)]}</h2><p>{row.reason}</p><p className="small-note">{row.progress}</p>{events(row)}</article>)}</details>}
    <Link className="text-link" to="/settings">Настройки аккаунта</Link>
    {selected && <Modal title={resolutionActions[selected.action]} decoration={false} closeLabel="Назад" onClose={() => { if (!busy) setSelected(null) }}><p>{selected.row.reason}</p><label className="field">{selected.action === 'submit_correction' ? 'Что исправлено' : 'Что нужно пересмотреть'}<textarea value={message} maxLength={1000} disabled={busy} onChange={event => { setMessage(event.target.value); command.current = crypto.randomUUID() }} /></label><button className="button button-primary" disabled={busy || message.trim().length < 3} onClick={() => void send()}>{busy ? 'Отправляем…' : 'Отправить на рассмотрение'}</button>{error && <p role="alert">{error}</p>}</Modal>}
  </section>
}

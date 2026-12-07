import { DecisionReason } from './DecisionReason'
import { useLayoutEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAppData } from '../../state/context'
import { moderationActions, resolutionActions, profileFields, type ProfileField, type ModerationAction, type ModerationCase, type ModerationParticipant as Participant, type Resolution } from '../../api/moderationActions'
import { caseState, stateLabels } from '../../lib/moderationPresentation'
import { ProfilePhoto } from '../PhotoViewer'
import { Modal } from '../ui'
import { DetailDrawer } from './DetailDrawer'
import { useTaskPanel, type TaskPanel } from './taskPanel'


export function ModerationParticipant({ task }: { task?: TaskPanel }) {
  const { admin } = useAppData()
  const [params] = useSearchParams()
  const [data, setData] = useState<Participant | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [action, setAction] = useState<ModerationAction>('warning'), [reason, setReason] = useState(''), [note, setNote] = useState(''), [until, setUntil] = useState('')
  const [field, setField] = useState<ProfileField>('bio'), [editing, setEditing] = useState(false)
  const [resolution, setResolution] = useState<{ row: ModerationCase; action: Resolution } | null>(null), [confirm, setConfirm] = useState(false)
  const flight = useRef(false), commandId = useRef(crypto.randomUUID()), generation = useRef(0)
  const [targetId, setTargetId] = useState('')
  const reasonField = useRef<HTMLTextAreaElement>(null), editorHeading = useRef<HTMLHeadingElement>(null)
  const [futureUntil, setFutureUntil] = useState(false)
  function edit() { commandId.current = crypto.randomUUID(); setError('') }
  useLayoutEffect(() => {
    if (!editing) return
    editorHeading.current?.focus({ preventScroll: true })
    editorHeading.current?.scrollIntoView({ block: 'start' })
  }, [editing, resolution?.row.id, resolution?.action])
  async function open(id: string) {
    const turn = ++generation.current; setBusy(true); setError(''); setData(null); setResolution(null); setEditing(false); setReason(''); setNote(''); commandId.current = crypto.randomUUID()
    try {
      const user = id.startsWith('user:') ? id.slice(5) : (await admin.moderationCase(id)).user_id!
      const value = await admin.moderationParticipant(user, params.get('plan_context') ?? undefined)
      if (turn === generation.current) { setData(value); setTargetId(user); setAction(value.allowed_actions[0] ?? 'warning') }
    } catch (e) { if (turn === generation.current) setError(e instanceof Error ? e.message : 'Карточка недоступна') }
    finally { if (turn === generation.current) setBusy(false) }
  }
  useTaskPanel(task, open, busy && !!data)
  async function save() {
    if (!data || flight.current || reason.trim().length < 3) return
    flight.current = true; setBusy(true); setError('')
    try {
      const common = { command_id: commandId.current, reason: reason.trim(), internal_note: note.trim() }
      if (resolution) await admin.moderationResolve(resolution.row.id, { ...common, expected_version: resolution.row.version, action: resolution.action, profile_version: resolution.row.profile_version })
      else await admin.moderationImpose(targetId, { ...common, expected_version: data.version, confirm_user_id: targetId, profile_version: data.profile_version, action, ...(action === 'require_profile' ? { profile_field: field } : {}), ...(action === 'temporary_block' ? { expires_at: new Date(until).toISOString() } : {}), ...(action === 'hide_plan' && data.plan ? { plan_id: data.plan.id, plan_version: data.plan.version } : {}) })
      setData(await admin.moderationParticipant(targetId, params.get('plan_context') ?? undefined)); setConfirm(false); setResolution(null); setEditing(false); setReason(''); setNote(''); commandId.current = crypto.randomUUID(); task?.onResolved()
    } catch (e) { setError(e instanceof Error ? e.message : 'Решение не сохранено') }
    finally { flight.current = false; setBusy(false) }
  }
  const label = resolution ? resolutionActions[resolution.action] : moderationActions[action]
  const allowed = !!data && (resolution ? resolution.row.allowed_resolutions?.includes(resolution.action) : data.allowed_actions.includes(action))
  const valid = allowed && reason.trim().length >= 3 && (resolution || action !== 'temporary_block' || futureUntil) && (resolution || action !== 'hide_plan' || data?.plan)
  const effect = resolution ? resolution.action === 'reverse' ? 'Это решение будет отмечено ошибочным. Остальные меры сохранятся.' : 'Снимется только выбранное ограничение. Другие меры сохранятся.' : action === 'warning' ? 'Участник увидит предупреждение. Доступ не ограничивается.' : action === 'require_profile' ? 'Публикации, отклики и сообщения будут недоступны до принятия исправлений анкеты.' : action === 'require_photo' ? 'Потребуется заменить основное фото и подтвердить новое. Снимется только это требование.' : action === 'hide_plan' ? 'Выбранный план будет скрыт из каталога. Остальные планы не меняются.' : action === 'legacy_lift' ? 'Снимется прежний флаг блокировки. Независимые меры сохранятся.' : 'Публикации, отклики, принятие и сообщения будут ограничены. Исправления и свой повторный разбор остаются доступны.'
  const nextStep = action === 'require_photo' ? 'Заменить фото → подтвердить новое → дождаться проверки.' : action === 'require_profile' ? 'Исправить ' + profileFields[field].toLocaleLowerCase('ru') + ', сохранить и отправить исправления.' : 'Открыть решение в настройках аккаунта.'
  function caseCard(row: ModerationCase) {
    return <article className="admin-measure" key={row.id}><strong>{stateLabels[caseState(row)]}</strong><p>{row.reason}</p><p className="small-note">{row.progress}{row.expires_at ? ' · До ' + new Date(row.expires_at).toLocaleString('ru-RU') : ''}</p>
      {!task?.completed && row.allowed_resolutions?.map(value => <button key={value} className="text-link" disabled={busy} onClick={() => { setResolution({ row, action: value }); setEditing(true); setReason(''); setNote(''); edit() }}>{resolutionActions[value]}</button>)}
      {row.resolution_unavailable_reason && <p className="small-note">{row.resolution_unavailable_reason}</p>}
      <details><summary>История · {row.history.length}</summary>{row.history.map((event, index) => <p key={index}><strong>{resolutionActions[event.action as keyof typeof resolutionActions] || moderationActions[event.action as ModerationAction] || event.action}</strong> · {new Date(event.at).toLocaleString('ru-RU')}<br />{event.reason}{event.internal_note && <><br />Внутренняя заметка: {event.internal_note}</>}</p>)}</details>
      <details><summary>Доставка уведомления</summary>{row.delivery?.map((job, index) => <p key={index}>{({ sent: 'Отправлено', pending: 'Ожидает отправки', retry: 'Повтор доставки', leased: 'Обрабатывается', failed: 'Не доставлено', suppressed: 'Не отправлено' }[job.state] || job.state)}{job.reason ? ' · ' + job.reason : ''}</p>)}<p className="small-note">Решение доступно в Mini App независимо от доставки.</p></details>
    </article>
  }
  return <section><DetailDrawer title="Проверка участника" selectionKey={task?.id ?? targetId} busy={busy} onClose={() => task?.onClose()} actions={<>{task?.nextAction}{data && !task?.completed && (editing ? <><button className="button button-primary" disabled={busy || !valid} onClick={() => setConfirm(true)}>{label}</button>{!valid && <p className="small-note">{!allowed ? data.unavailable_reason || 'Выбери доступную меру' : reason.trim().length < 3 ? 'Укажи понятную пользователю причину от 3 символов' : action === 'hide_plan' ? 'Открой карточку из соответствующего плана' : 'Укажи будущие дату и время окончания'}</p>}</> : !!data.allowed_actions.length && <button className="button button-primary" disabled={busy} onClick={() => { setEditing(true); setResolution(null) }}>Принять решение</button>)}</>}>
    {busy && !data && <p role="status">Загружаем карточку…</p>}{error && <p className="field-error" role="alert">{error}{data && <button className="text-link" disabled={busy} onClick={() => task && void open(task.id)}>Обновить карточку</button>}</p>}{!data && !busy && <button className="text-link" onClick={() => task && void open(task.id)}>Повторить</button>}
    {data && <div className="admin-participant">
      <div className="admin-participant-summary"><ProfilePhoto src={data.photo_url ? admin.mediaUrl(data.photo_url) : ''} name={data.name} className="admin-participant-portrait" /><div><h3>{data.name}{data.age ? ', ' + data.age : ''}</h3><span className="admin-status">{data.effective_restricted === undefined ? 'Доступ — по действующим мерам ниже' : data.effective_restricted ? 'Действия ограничены' : 'Без ограничения доступа'}</span><p className="small-note">Текущая анкета</p><details><summary>Посмотреть анкету</summary><p>{data.bio || 'Описание не заполнено'}</p></details></div></div>
      {data.unavailable_reason && <p role="status">{data.unavailable_reason}</p>}
      {!!data.cases.filter(row => row.active).length && <section><h3>Действующие меры</h3>{data.cases.filter(row => row.active).map(caseCard)}</section>}
      {editing && !task?.completed && <section className="admin-decision-editor"><h3 ref={editorHeading} tabIndex={-1}>{resolution ? label : 'Новое решение'}</h3><div className="admin-editor-fields">
        {!resolution && <label>Мера<select value={action} disabled={busy} onChange={event => { setAction(event.target.value as ModerationAction); edit() }}>{Object.entries(moderationActions).filter(([key]) => data.allowed_actions.includes(key as ModerationAction)).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>}
        {resolution && <p>{resolution.row.label}<button className="text-link" disabled={busy} onClick={() => { setResolution(null); edit() }}>Выбрать другую меру</button></p>}
        {!resolution && action === 'require_profile' && <label>Поле анкеты<select value={field} disabled={busy} onChange={event => { setField(event.target.value as ProfileField); edit() }}>{Object.entries(profileFields).map(([key,text]) => <option key={key} value={key}>{text}</option>)}</select></label>}
        {!resolution && action === 'temporary_block' && <label>Окончание блокировки<input type="datetime-local" value={until} disabled={busy} onChange={event => { setUntil(event.target.value); setFutureUntil(Number.isFinite(new Date(event.target.value).getTime()) && new Date(event.target.value).getTime() > Date.now()); edit() }} /></label>}
        <DecisionReason kind="moderation" disabled={busy} onChange={value => { setReason(value); edit() }} />
        <label>Причина для пользователя<textarea ref={reasonField} rows={3} maxLength={1000} value={reason} disabled={busy} onChange={event => { setReason(event.target.value); edit() }} /></label>
        <details><summary>Внутренняя заметка — необязательно</summary><label>Внутренняя заметка — необязательно<textarea rows={2} maxLength={1000} value={note} disabled={busy} onChange={event => { setNote(event.target.value); edit() }} /></label><p className="small-note">Участнику не показывается.</p></details>
      </div><div className="admin-decision-preview"><strong>Что изменится</strong><p>{effect}</p>{reason.trim() && <><strong>Участник увидит</strong><p>{reason}</p>{!resolution && <p>{nextStep}</p>}</>}</div><button className="text-link" disabled={busy} onClick={() => { setEditing(false); setResolution(null) }}>Отменить ввод решения</button></section>}
      {data.photo_requirement_unavailable_reason && <p className="small-note">{data.photo_requirement_unavailable_reason}</p>}
      {!!data.public_plans?.length && <details><summary>Опубликованные планы · {data.public_plan_count ?? data.public_plans.length}</summary>{data.public_plans.map(plan => <p key={plan.id}><Link className="text-link" to={'/admin?section=moderation&participant=' + targetId + '&plan_context=' + plan.id}>{plan.title}</Link></p>)}{(data.public_plan_count ?? 0) > data.public_plans.length && <p className="small-note">Показаны последние {data.public_plans.length} планов</p>}</details>}
      {data.plan && <p>Связанный план: <strong>{data.plan.title}</strong></p>}
      <details><summary>Связанные жалобы · {data.related_reports ?? 0}</summary><Link className="text-link" to={"/admin?section=moderation&user=" + targetId}>Открыть жалобы по участнику</Link></details><details><summary>Завершённые решения · {data.cases.filter(row => !row.active).length}</summary>{data.cases.filter(row => !row.active).map(caseCard)}</details>

      <details><summary>Технические сведения</summary><p className="admin-id">UUID {data.user_id}</p><p className="small-note">Версия аккаунта {data.version} · версия анкеты {data.profile_version ?? 'нет'}</p></details>
    </div>}
  </DetailDrawer>{confirm && <Modal title={label + '?'} decoration={false} closeLabel="Назад" onClose={() => { if (!busy) setConfirm(false) }}><p>{data?.name}</p><p>{reason}</p>{!resolution && action === 'temporary_block' && <p>До {new Date(until).toLocaleString('ru-RU')}</p>}<p className="small-note">{effect}</p><button className="button button-primary" disabled={busy} onClick={() => void save()}>{busy ? 'Сохраняем…' : 'Подтвердить решение'}</button>{error && <p role="alert">{error}</p>}</Modal>}</section>
}

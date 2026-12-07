import { DecisionReason } from './DecisionReason'
import { useTaskPanel, type TaskPanel } from './taskPanel'
import { ReasonHint } from '../ReasonHint'
import { useCallback, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAppData } from '../../state/context'
import { useAutoRefresh } from '../../lib/autoRefresh'
import { useResource } from './common'
import { DetailDrawer } from './DetailDrawer'
import { Modal } from '../ui'
import { erasureLabels } from '../../api/erasure'
import type { ErasureDetail, RetainedProfile } from '../../api/erasure'

export function ErasureQueue({ task }: { task?: TaskPanel } = {}) {
  const embedded = !!task
  const navigate = useNavigate()
  const { erasure, notify } = useAppData()
  const [state, setState] = useState('requested'), [offset, setOffset] = useState(0)
  const load = useCallback(() => embedded ? Promise.resolve({ items: [], total: 0, next_offset: null }) : erasure.erasureQueue(state, offset), [erasure, state, offset, embedded])
  const resource = useResource(`${state}:${offset}`, load)
  const [selected, setSelected] = useState<string | null>(null), [detail, setDetail] = useState<ErasureDetail | null>(null)
  const [trigger, setTrigger] = useState<HTMLElement | null>(null)
  const [held, setHeld] = useState<RetainedProfile | null>(null)
  const [action, setAction] = useState<'execute' | 'clarify' | 'escalate' | null>(null)
  const [reason, setReason] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('')
  const selection = useRef(0)
  useAutoRefresh(resource.refresh, !selected && !busy)
  function close() { task?.onClose(); selection.current++; setSelected(null); setDetail(null); setHeld(null); setAction(null); setError(''); setBusy(false) }
  async function open(id: string, source?: HTMLElement) {
    const turn = ++selection.current
    if (!selected) setTrigger(source ?? null)
    setSelected(id); setDetail(null); setHeld(null); setAction(null); setError(''); setBusy(true)
    try {
      let value = await erasure.erasureDetail(id)
      if (value.state === 'requested') {
        const reviewed = await erasure.erasureDecision(value, 'review')
        if (!('user_id' in reviewed)) throw new Error('Доступ к заявке изменился')
        value = reviewed
      }
      if (turn === selection.current) setDetail(value)
    } catch (e) { if (turn === selection.current) setError(e instanceof Error ? e.message : 'Не удалось открыть заявку') }
    finally { if (turn === selection.current) setBusy(false) }
  }
  useTaskPanel(task, open, busy && !!detail)
  async function submit() {
    if (!detail || !action || busy) return
    setBusy(true); setError('')
    try {
      const updated = await erasure.erasureDecision(detail, action, reason)
      if (!('user_id' in updated)) {
        close(); notify(updated.state === 'completed' ? 'Аккаунт удалён' : updated.state_label)
        navigate('/settings'); return
      }
      setDetail(updated); setAction(null); setReason(''); resource.refresh(); task?.onResolved()
      notify(updated.state === 'completed' ? 'Аккаунт удалён' : updated.state_label)
    } catch (e) { setError(e instanceof Error ? e.message : 'Не удалось выполнить действие') }
    finally { setBusy(false) }
  }
  const active = detail && !['completed', 'withdrawn'].includes(detail.state)
  return <section className="admin-panel"><h2>Удаление аккаунтов</h2>
    <p className="small-note">Заявки исполняются по просьбе пользователя. Совместная история минимизируется, закрытая карточка анкеты хранится 14 дней</p>
    <label className="field">Статус заявки<select value={state} onChange={e => { setState(e.target.value); setOffset(0) }}><option value="">Все заявки</option>{Object.entries(erasureLabels).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></label>
    {resource.loading && !resource.data && <p role="status">Загружаем заявки…</p>}
    {resource.error && <p role="alert">{resource.error} <button className="text-link" onClick={resource.refresh}>Повторить</button></p>}
    {!resource.loading && resource.data?.items.length === 0 && <p>Заявок с этим статусом нет</p>}
    <div className="admin-list">{resource.data?.items.map(row => <article className="admin-panel" key={row.id}><h3>{row.name}</h3><p className="small-note">{new Date(row.created_at).toLocaleString('ru-RU')}</p><div className="place-review-row-actions"><span className="small-note">{row.state_label}</span><button className="button button-outline" onClick={event => void open(row.id, event.currentTarget)}>Открыть заявку</button></div></article>)}</div>
    <div className="plan-actions">{offset > 0 && <button className="text-link" onClick={() => setOffset(Math.max(0, offset-20))}>Назад</button>}{resource.data?.next_offset != null && <button className="text-link" onClick={() => setOffset(resource.data!.next_offset!)}>Далее</button>}</div>
    {selected && <DetailDrawer title="Заявка на удаление" status={detail?.state_label} selectionKey={selected} returnFocus={trigger} busy={busy && !!detail} onClose={close} closeLabel="Закрыть заявку" actions={<>{task?.nextAction}{!task?.completed && active && <><button className="button button-primary" disabled={busy || detail.owner_protected || detail.state === 'clarification'} onClick={() => { setError(''); setAction('execute') }}>{detail.state === 'processing' ? 'Повторить исполнение' : 'Удалить аккаунт'}</button>{detail.state !== 'processing' && <><button className="button button-outline" disabled={busy} onClick={() => { setReason(''); setAction('clarify') }}>Запросить уточнение</button><button className="button button-outline" disabled={busy} onClick={() => { setReason(''); setAction('escalate') }}>Передать администратору</button></>}</>}</>}>
      {busy && !detail && <p role="status">Загружаем заявку…</p>}{error && <p role="alert" className="field-error">{error}</p>}
      {!busy && !detail && error && <button className="text-link" onClick={() => void open(selected)}>Повторить</button>}
      {detail && <><h3>{detail.name}</h3><p className="small-note">Запрос от {new Date(detail.created_at).toLocaleString('ru-RU')}</p>
        {detail.owner_protected && <p role="status">Сначала владелец должен передать права и отозвать свою роль. Заявку нельзя произвольно отклонить</p>}
        {detail.state === 'clarification' && <p role="status">Ожидаем уточнение пользователя. Исполнение удаления станет доступно после его ответа</p>}
        {detail.reason && <p>Сообщение по заявке: {detail.reason}</p>}
        <p>Будущих встреч: {detail.future_meetings}</p><p className="small-note">Связанных записей: {detail.related_records.reduce((sum, item) => sum + item.count, 0)}</p>
        <h4>Что удаляется</h4><ul>{detail.preview.delete.map(text => <li key={text}>{text}</li>)}</ul>
        <h4>Что сохраняется ограниченно</h4><ul>{detail.preview.retain.map(text => <li key={text}>{text}</li>)}</ul>
        {detail.retained_profile_available && !held && <button className="button button-outline" disabled={busy} onClick={async () => { setBusy(true); setError(''); try { setHeld(await erasure.retainedProfile(detail.id)) } catch (e) { setError(e instanceof Error ? e.message : 'Карточка недоступна') } finally { setBusy(false) } }}>Открыть закрытую карточку</button>}
        {held && <div className="admin-panel erasure-retained"><strong>{held.label}</strong><p className="small-note">Карточка будет стёрта {new Date(held.expires_at).toLocaleString('ru-RU')}</p><h3>{held.name}{held.profile ? `, ${held.profile.age}` : ''}</h3>{held.photo_url && <img src={erasure.mediaUrl(held.photo_url)} alt="Фото удалённой анкеты" />}<p>{held.profile?.bio}</p></div>}
        <details><summary>История заявки</summary>{detail.history.map((event, index) => <p key={index}>{erasureLabels[event.state]} · {new Date(event.at).toLocaleString('ru-RU')}<br /><span className="small-note">{event.actor_id === detail.user_id ? 'Пользователь' : `Сотрудник · ${event.actor_id.slice(0, 8)}`}</span>{event.reason ? ` · ${event.reason}` : ''}</p>)}</details>
      </>}
    </DetailDrawer>}
    {action && detail && <Modal title={action === 'execute' ? `Удалить аккаунт «${detail.name}»?` : action === 'clarify' ? 'Запросить уточнение' : 'Передать администратору'} decoration={false} closeLabel="Отмена" onClose={() => { if (!busy) setAction(null) }}>
      {action === 'execute' ? <><p>Это необратимое действие. Будущие планы и встречи закроются, сессии будут отозваны, общая история — обезличена</p><p className="small-note">Закрытая карточка анкеты останется на 14 дней. Код аккаунта: {detail.user_id.slice(-8)}</p></> : <label className="field">Причина и необходимое действие<textarea value={reason} maxLength={500} onChange={event => setReason(event.target.value)} /></label>}
      {action !== 'execute' && <DecisionReason kind="erasure" disabled={busy} onChange={setReason} />}{action !== 'execute' && <ReasonHint value={reason} />}<button className="button button-primary" disabled={busy || action !== 'execute' && reason.trim().length < 3} onClick={() => void submit()}>{busy ? 'Выполняем…' : action === 'execute' ? 'Удалить аккаунт' : 'Отправить'}</button>{error && <p className="field-error" role="alert">{error}</p>}
    </Modal>}
  </section>
}

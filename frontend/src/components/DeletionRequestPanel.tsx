import { useEffect, useState } from 'react'
import { ChevronRight, Trash2 } from 'lucide-react'
import { useAppData } from '../state/context'
import type { ErasureRequest } from '../api/erasure'
import { Modal } from './ui'

export function DeletionRequestPanel() {
  const { authorization, erasure } = useAppData()
  const userId = authorization.status === 'verified' ? authorization.userId : ''
  const [model, setModel] = useState<{ owner: string; request: ErasureRequest | null } | null>(null)
  const [confirm, setConfirm] = useState(false), [busy, setBusy] = useState(false)
  const [error, setError] = useState(''), [reply, setReply] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  const current = model && (!userId || model.owner === userId) ? model.request : null
  useEffect(() => {
    if (!userId) return
    let live = true
    void erasure.erasureRequest().then(value => { if (live) { setModel({ owner: userId, request: value.request }); setError('') } })
      .catch(e => { if (live) setError(e instanceof Error ? e.message : 'Не удалось загрузить заявку') })
    return () => { live = false }
  }, [erasure, userId, refresh])
  useEffect(() => {
    if (!current || ['completed', 'withdrawn'].includes(current.state)) return
    let live = true, flight = false
    async function poll() {
      if (flight || document.visibilityState !== 'visible') return
      flight = true
      try {
        const value = current!.receipt_token ? await erasure.erasureStatus(current!.receipt_token) : userId ? await erasure.erasureRequest() : null
        if (live && value) setModel(previous => previous && ({ ...previous, request: value.request && { ...value.request, receipt_token: current!.receipt_token } }))
      } catch { /* Последнее подтверждённое состояние сохраняется; ручной повтор доступен. */ }
      finally { flight = false }
    }
    const timer = window.setInterval(() => void poll(), 10000)
    window.addEventListener('focus', poll)
    return () => { live = false; clearInterval(timer); window.removeEventListener('focus', poll) }
  }, [current, erasure, userId])
  async function act(action: 'create' | 'withdraw' | 'reply') {
    if (busy) return
    setBusy(true); setError('')
    try {
      const result = action === 'create' ? await erasure.createErasure() : await erasure.erasureOwnAction(current!, action, reply ?? '')
      setModel({ owner: userId, request: result.request }); setConfirm(false); setReply(null)
    } catch (e) { setError(e instanceof Error ? e.message : 'Не удалось сохранить заявку') }
    finally { setBusy(false) }
  }
  if (!userId && !current) return null
  const active = current && !['withdrawn', 'completed'].includes(current.state)
  return <div className="settings-danger erasure-settings" id="erasure-request">
    {current && <div className="settings-erasure-status" role="status"><strong>{current.state_label}</strong>
      <p className="small-note">Запрос от {new Date(current.created_at).toLocaleDateString('ru-RU')}</p>
      {current.reason && <p>Сообщение по заявке: {current.reason}</p>}
      {current.state === 'completed' && <><p>Аккаунт удалён. Прежнюю анкету восстановить нельзя</p><p className="small-note">Закрытая карточка анкеты удаляется через 14 дней, обычные резервные копии хранятся до 14 дней. Старая копия не должна восстановить аккаунт</p></>}
      {current.state === 'processing' && <p className="small-note">Удаление исполняется. Окончание появится после проверки очистки</p>}
      {current.can_withdraw && userId && <button type="button" className="text-link" disabled={busy} onClick={() => void act('withdraw')}>Отозвать заявку</button>}
      {active && current.state !== 'processing' && userId && <button type="button" className="text-link" disabled={busy} onClick={() => setReply('')}>Написать по заявке</button>}
    </div>}
    {userId && !active && current?.state !== 'completed' && <button type="button" className="settings-row" disabled={busy} onClick={() => { setError(''); setConfirm(true) }}><Trash2 size={20} /><span><strong>Запросить удаление аккаунта</strong></span><ChevronRight size={18} /></button>}
    {error && <p className="field-error" role="alert">{error} <button className="text-link" onClick={() => { setError(''); setRefresh(value => value+1) }}>Обновить заявку</button></p>}
    {confirm && <Modal title="Запросить удаление аккаунта?" decoration={false} closeLabel="Отмена" onClose={() => { if (!busy) setConfirm(false) }}>
      <p>Отправим заявку модератору. После удаления аккаунта анкета и личные данные будут удалены, а восстановить прежний профиль не получится</p>
      <p className="small-note">Действующие планы и встречи будут закрыты. Другим участникам останутся их сообщения и обезличенная история, вместо твоих сообщений — «Сообщение удалено»</p>
      <p className="small-note">Модератору останется закрытая карточка анкеты на 14 дней, затем она стирается. Обычные резервные копии хранятся до 14 дней. Заявку можно отозвать до начала исполнения</p>
      <button type="button" className="button button-outline" disabled={busy} onClick={() => void act('create')}>{busy ? 'Отправляем…' : 'Отправить заявку'}</button>
      {error && <p role="alert" className="field-error">{error}</p>}
    </Modal>}
    {reply !== null && <Modal title="Сообщение по заявке" decoration={false} closeLabel="Отмена" onClose={() => { if (!busy) setReply(null) }}><label className="field">Ответ или вопрос администрации<textarea value={reply} maxLength={500} onChange={event => setReply(event.target.value)} /></label><button type="button" className="button button-primary" disabled={busy || reply.trim().length < 3} onClick={() => void act('reply')}>Отправить сообщение</button>{error && <p role="alert" className="field-error">{error}</p>}</Modal>}
  </div>
}

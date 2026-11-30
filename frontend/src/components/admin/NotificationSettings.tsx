import { useCallback, useState } from 'react'
import { useAppData } from '../../state/context'
import { useResource } from './common'

export function NotificationSettings() {
  const [open, setOpen] = useState(false)
  return <details className="admin-notification-settings" onToggle={event => setOpen(event.currentTarget.open)}><summary>Уведомления модерации</summary>{open && <Subscription />}</details>
}

function Subscription() {
  const { safety } = useAppData()
  const load = useCallback(() => safety.moderationNotificationSettings(), [safety])
  const settings = useResource('moderation-notifications', load)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function toggle() {
    if (!settings.data || busy) return
    setBusy(true); setError('')
    try {
      await safety.setModerationNotificationSettings(!settings.data.enabled, settings.data.version)
      settings.refresh()
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Не удалось сохранить настройку') }
    finally { setBusy(false) }
  }
  return <div className="admin-notification-content">
    {settings.data && <><label><input type="checkbox" checked={settings.data.enabled} disabled={busy} onChange={() => void toggle()} />Получать уведомления модерации в Telegram</label>
      {settings.data.enabled && (!settings.data.bot_ready || !settings.data.bot_notifications_enabled) && <p className="small-note">Открой бота, нажми «Старт» и включи уведомления в его настройках</p>}</>}
    {(error || settings.error) && <p role="alert">{error || settings.error} <button type="button" className="text-link" onClick={settings.refresh}>Повторить</button></p>}
  </div>
}

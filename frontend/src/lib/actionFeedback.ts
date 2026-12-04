import type { AuthorizationState } from '../types'

export function authorizationFeedback(value: AuthorizationState) {
  if (value.status === 'verified' || value.status === 'checking') return null
  const code = value.code
  if (code === 'TELEGRAM_AUTH_EXPIRED') return {
    title: 'Нужно повторить вход',
    message: 'Вход через Telegram устарел. Закрой мини-приложение и открой его заново, чтобы сохранить анкету',
    reason: 'Вход устарел — открой приложение заново', retry: false,
  }
  if (code === 'TELEGRAM_AUTH_INVALID' || code === 'AUTH_CONTEXT_CHANGED' || code === 'SESSION_CONTEXT_MISMATCH') return {
    title: 'Нужно открыть приложение заново',
    message: 'Не удалось подтвердить текущий аккаунт. Закрой мини-приложение и открой его кнопкой бота в нужном Telegram-аккаунте.',
    reason: 'Не удалось подтвердить текущий аккаунт', retry: false,
  }
  if (value.status === 'error') return {
    title: 'Не удалось выполнить вход', message: value.message,
    reason: value.message, retry: code === 'NETWORK_ERROR' || code === 'API_UNAVAILABLE' || code === 'SESSION_COOKIE_UNAVAILABLE' || (value.httpStatus !== undefined && value.httpStatus >= 500),
  }
  return {
    title: 'Нужно повторить вход',
    message: code ? 'Сессия завершилась. Повтори вход, затем нажми «Сохранить анкету» ещё раз. Если Telegram попросит — переоткрой мини-приложение.' : 'Открой мини-приложение кнопкой бота в Telegram, чтобы сохранить анкету.',
    reason: code ? 'Для сохранения нужно повторить вход' : 'Для сохранения нужен вход через Telegram', retry: !!code,
  }
}

export function focusFirstInvalid(container: ParentNode | null) {
  const field = container?.querySelector<HTMLElement>('[aria-invalid="true"]')
  field?.scrollIntoView({ block: 'center', behavior: 'instant' })
  field?.focus({ preventScroll: true })
}

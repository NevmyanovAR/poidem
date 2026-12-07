import type { Page } from '@playwright/test'
import { scenario, author, responder, planId } from '../connectionScenario'
import type { ModerationCase, OwnModeration } from '../../src/api/moderationActions'

export const uxIds = { person: author, viewer: responder, profile: '00000000-0000-4000-8000-000000009301', photo: '00000000-0000-4000-8000-000000009302' }
const at = '2026-12-01T10:00:00Z'
export type UxVariant = 'two' | 'cancelled' | 'pending' | 'photo' | 'disabled' | 'expired' | 'invitation' | 'warning'
export function uxRow(action: ModerationCase['action'], state: string, extra: Record<string, unknown> = {}) {
  return { id: action === 'require_photo' ? uxIds.photo : uxIds.profile, case_id: action === 'require_photo' ? uxIds.photo : uxIds.profile,
    action, label: action === 'require_photo' ? 'Нужно заменить и подтвердить фото' : 'Нужно исправить анкету', reason: action === 'require_photo' ? 'Основное фото должно показывать тебя, а не другого человека' : 'Уточни описание анкеты: расскажи о себе своими словами',
    created_at: at, expires_at: null, version: 2, case_version: 2, active: true, lifted: false, progress: 'Нужно исправить анкету', next_actor: 'Ты', review_requested: false, plan_id: null, history: [{ action, reason: 'Публичная причина решения', at }],
    ui_state: state, profile_field: action === 'require_profile' ? 'bio' : null, can_request_review: true, can_submit_correction: false, ...extra } as ModerationCase
}

// Synthetic contract fixtures only. Never used by the manual local server.
export async function moderationUx(page: Page, variant: UxVariant = 'two', role = 'user') {
  await scenario().install(page, responder)
  let rows: ModerationCase[] = [uxRow('require_profile', 'profile_edit'), uxRow('require_photo', 'photo_replace')]
  if (variant === 'cancelled') rows = [uxRow('require_photo', 'cancelled', { active: false, lifted: true, can_request_review: false, progress: 'Ошибочное решение отменено', next_actor: 'Готово', terminal_action: 'reverse', resolved_at: at, history: [{ action: 'reverse', reason: 'Отменено после повторной сверки', at }] })]
  if (variant === 'pending') rows = [uxRow('require_profile', 'correction_pending', { review_requested: true, progress: 'Исправления отправлены на проверку', next_actor: 'Модератор', can_request_review: false })]
  if (['photo','disabled','expired'].includes(variant)) rows = [uxRow('require_photo', 'photo_verify', { progress: 'Новое фото сохранено — отправь на проверку' })]
  if (variant === 'invitation') rows = []
  if (variant === 'warning') rows = [uxRow('warning', 'warning', { label: 'Предупреждение', reason: 'Пожалуйста, общайся уважительно' })]
  const profile = { user_id: responder, name: 'Тестовый участник', age: 24, gender_code: 'woman', preference_code: 'any', bio: 'Описание только для изолированного теста', photo: { id: responder, url: '/images/gallery.jpeg' }, interest_ids: ['art','coffee','walks'], version: 1, moderation_status: 'not_submitted' }
  const own = { restricted: rows.some(row => row.active && row.action !== 'warning'), items: rows } as OwnModeration
  const verification = { photo_id: responder, available: variant !== 'disabled', state: variant === 'expired' ? 'expired' : 'unverified', photo_verified: false, consent_version: 'synthetic-only', consent_text: 'Синтетическое согласие теста', request: null, retention: { pending_hours: 72, reviewed_hours: 0 } }
  const participant = { user_id: author, version: 1, profile_version: 1, name: 'Анна Александрова', age: 25, bio: 'Описание анкеты для сравнения интерфейсов. '.repeat(5), photo_url: '/images/gallery.jpeg', effective_restricted: true, allowed_actions: ['warning','require_profile','require_photo','temporary_block','permanent_block','hide_plan'], unavailable_reason: null, photo_requirement_unavailable_reason: null,
    cases: rows.map(row => ({ ...row, allowed_resolutions: row.action === 'require_photo' ? ['reverse'] : ['reverse','lift'], profile_version: 1 })), plan: { id: planId, title: 'Встреча в галерее', version: 1 }, public_plans: [{ id: planId, title: 'Встреча в галерее', version: 1 }], public_plan_count: 1 }
  const data = { own, verification, participant, commands: [] as Record<string, unknown>[], fail: false, profile }
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === '/api/v1/auth/telegram') return json({ user: { id: responder, account_status: 'active' }, authorization: { method: 'telegram_init_data', verified_at: at }, csrf_token: 'synthetic-only', profile: data.profile })
    if (path === '/api/v1/me/moderation') return json(data.own)
    if (path === '/api/v1/me/photo-verification') return json(data.verification)
    if (path.startsWith('/api/v1/me/moderation/') && path.endsWith('/review')) {
      const command = request.postDataJSON(); data.commands.push(command)
      if (data.fail) return json({ error: { code: 'MODERATION_VERSION_CONFLICT', message: 'Данные изменились. Обнови решение' } }, 409)
      data.own.items = data.own.items.map(row => path.includes(row.id) ? { ...row, review_requested: true, can_submit_correction: false, ui_state: command.action === 'submit_correction' ? 'correction_pending' : 'review_pending', next_actor: 'Модератор' } as ModerationCase : row)
      return json(data.own)
    }
    if (path === '/api/v1/me/profile' && request.method() === 'PUT') {
      const fields = request.postDataJSON(); Object.assign(data.profile, fields, { version: data.profile.version + 1 })
      data.own.items = data.own.items.map(row => row.action === 'require_profile' ? { ...row, can_submit_correction: true, ui_state: 'profile_saved' } as ModerationCase : row)
      return json({ profile: data.profile })
    }
    if (path === '/api/v1/admin/session') return role === 'user' ? json({ error: { code: 'FORBIDDEN', message: 'Недостаточно прав' } }, 403) : json({ role, permissions: role === 'moderator' ? ['moderation'] : ['users','plans','moderation','analytics','system','editorial','team'] })
    if (path === '/api/v1/admin/moderation/queue') return json({ items: [], total: 0, counts: { reports:0,photos:0,places:0,reviews:0,erasures:0,cases:0 }, next_cursor: null, server_time: at })
    if (path === '/api/v1/admin/places') return json({ items: [], total: 0, next_offset: null })
    if (path === `/api/v1/admin/moderation/users/${author}`) return json(data.participant)
    if (path.startsWith('/api/v1/admin/moderation/cases/')) return json(data.participant.cases[0])
    if (path.endsWith('/actions') && path.includes('/admin/moderation/')) { data.commands.push(request.postDataJSON()); return json(data.participant.cases[0]) }
    if (path === '/api/v1/admin/audit') return json({ items: [], total: 0, next_offset: null })
    if (path === `/api/v1/admin/users/${author}`) return json({ id: author, name: 'Анна Александрова', age: 25, state: 'active', effective_restricted: true, profile_state: 'approved', created_at: at, photo_url: '/images/gallery.jpeg', plans: 1, matches: 1, related_reports: 0 })
    if (path === '/api/v1/admin/users') return json({ items: [{ id: author, name: 'Анна Александрова', state: 'active', effective_restricted: true, profile_state: 'approved', created_at: at, photo_url: '/images/gallery.jpeg', plans: 1, matches: 1 }], total: 1, next_cursor: null })
    return route.fallback()
  })
  return data
}

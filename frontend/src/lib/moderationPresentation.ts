import { profileFields, type ModerationCase, type ModerationUiState } from '../api/moderationActions'

export function caseState(row: ModerationCase): ModerationUiState {
  if (row.ui_state) return row.ui_state
  if (!row.active) return row.history.at(-1)?.action === 'reverse' ? 'cancelled' : row.lifted ? 'completed' : 'expired'
  if (row.review_requested) return 'review_pending'
  if (row.action === 'require_profile') return row.can_submit_correction ? 'profile_saved' : 'profile_edit'
  if (row.action === 'require_photo') return 'photo_replace'
  return row.action
}
export const stateLabels: Record<ModerationUiState, string> = {
  profile_edit: 'Исправь анкету', profile_saved: 'Изменения сохранены', correction_pending: 'Исправления на проверке',
  photo_replace: 'Замени фотографию', photo_verify: 'Подтверди новое фото', photo_pending: 'Фото на проверке', review_pending: 'Повторный разбор',
  warning: 'Предупреждение', temporary_block: 'Временное ограничение', permanent_block: 'Доступ ограничен', hide_plan: 'План скрыт',
  legacy_review: 'Прежнее ограничение', legacy_lift: 'Ограничение снято', completed: 'Выполнено', cancelled: 'Решение отменено', expired: 'Срок закончился',
}
export function correctionUrl(row: ModerationCase) {
  const field = row.action === 'require_photo' ? 'photo' : row.profile_field
  return `/profile?correction=${encodeURIComponent(row.id)}${field ? `&field=${field}` : ''}`
}
export function correctionLabel(row: ModerationCase) {
  return row.action === 'require_photo' ? 'Заменить фото' : row.profile_field ? `Исправить ${profileFields[row.profile_field].toLocaleLowerCase('ru')}` : 'Исправить анкету'
}
export function caseTitle(row: ModerationCase) {
  return caseState(row) === 'profile_edit' && row.profile_field
    ? `Исправь ${profileFields[row.profile_field].toLocaleLowerCase('ru')}${row.profile_field === 'bio' ? ' анкеты' : ''}`
    : stateLabels[caseState(row)]
}
export const waiting = (row: ModerationCase) => ['photo_pending', 'correction_pending', 'review_pending'].includes(caseState(row))

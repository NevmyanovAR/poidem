export const moderationActions = { legacy_review: 'Повторный разбор прежней блокировки', legacy_lift: 'Снять прежнюю блокировку аккаунта', warning: 'Предупреждение', require_profile: 'Исправить анкету', require_photo: 'Заменить и подтвердить фото', temporary_block: 'Временная блокировка', permanent_block: 'Бессрочная блокировка', hide_plan: 'Скрыть план' }
export type ModerationAction = keyof typeof moderationActions
export const resolutionActions = { lift: 'Снять ограничение', reverse: 'Отменить ошибочное решение', approve_correction: 'Принять исправления', request_review: 'Запросить повторный разбор', submit_correction: 'Отправить исправления на проверку', photo_correction_approved: 'Актуальное фото подтверждено' }
export type Resolution = 'lift' | 'reverse' | 'approve_correction' | 'request_review' | 'submit_correction'
export const profileFields = { name: 'Имя', bio: 'Описание', age: 'Возраст', gender_code: 'Пол', preference_code: 'Предпочтения', interest_ids: 'Интересы' }
export type ProfileField = keyof typeof profileFields
export type ModerationUiState = 'profile_edit' | 'profile_saved' | 'correction_pending' | 'photo_replace' | 'photo_verify' | 'photo_pending' | 'review_pending' | 'warning' | 'temporary_block' | 'permanent_block' | 'hide_plan' | 'legacy_review' | 'legacy_lift' | 'completed' | 'cancelled' | 'expired'
export interface ModerationCase {
  ui_state?: ModerationUiState; profile_field?: ProfileField | null; can_request_review?: boolean
  plan_title?: string | null
  can_submit_correction?: boolean; id: string; case_id: string; action: ModerationAction; label: string; reason: string; created_at: string; expires_at: string | null; version: number; case_version: number; active: boolean; lifted: boolean; progress: string; next_actor: string; review_requested: boolean; plan_id: string | null
  history: { action: string; reason: string; at: string; internal_note?: string | null }[]
  user_id?: string; user_version?: number; profile_version?: number; source?: string
  delivery?: { state: string; reason: string | null; sent_at: string | null }[]
  allowed_resolutions?: Resolution[]; resolution_unavailable_reason?: string | null
}
export interface OwnModeration { restricted: boolean; legacy_account_restricted?: boolean; user_version?: number; items: ModerationCase[] }
export interface ModerationParticipant { related_reports?: number; public_plans?: { id: string; title: string; version: number }[]; public_plan_count?: number; user_id: string; version: number; effective_restricted?: boolean; profile_version?: number | null; name: string; age: number | null; bio: string | null; photo_url: string | null; allowed_actions: ModerationAction[]; unavailable_reason: string | null; photo_requirement_unavailable_reason: string | null; cases: ModerationCase[]; plan?: { id: string; title: string; version: number } | null }
export interface ModerationCommand { command_id: string; expected_version: number; reason: string; internal_note?: string }
export interface ImposeCommand extends ModerationCommand { action: ModerationAction; confirm_user_id: string; profile_version?: number | null; expires_at?: string; plan_id?: string; plan_version?: number; profile_field?: ProfileField }
export interface ResolveCommand extends ModerationCommand { action: Resolution; profile_version?: number }

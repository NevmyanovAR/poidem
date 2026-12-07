export type SafetyTarget = 'profile' | 'plan' | 'match' | 'chat' | 'message'
export type ReportReason = 'content' | 'harassment' | 'fraud' | 'fake' | 'danger' | 'other'
export interface BlockedUser { id: string; name: string; age: number | null; created_at: string; display_code: string; photo_url: string | null; context: string | null; context_saved_later: boolean }
export interface SafetyContext {
  target_type: Exclude<SafetyTarget, 'message'>
  context_type: 'plan' | 'response' | 'match'
  context_id: string
}
export interface SafetyReport { id: string; state: 'pending' | 'reviewed'; target_type: SafetyTarget; reason_code: ReportReason; created_at: string }
export interface ReportDetail extends SafetyReport {
  action_unavailable_reason?: string | null
  current?: { subject: { user_id?: string; name: string; age: number; bio: string; interests: string[]; version: number; photo_url: string | null } | null; subject_unavailable: boolean; plan: { id: string; title: string; description: string; place: string; starts_at: string; version: number; publication_status: string; moderation_status: string } | null }
  comment: string | null
  evidence: { name?: string; age?: number; bio?: string; photo_id?: string; title?: string; description?: string; place?: string; starts_at?: string; reported_message_id?: string; messages?: { id: string; text: string; speaker: 'reporter' | 'reported'; created_at: string }[] }
  can_hide_plan: boolean
  meeting_review?: { match_id: string; current: import('./feedback').MeetingResult; at_report: import('./feedback').MeetingResult | null; events?: { kind: string; created_at: string; details: { kind?: string } }[] } | null
  decisions: { action: string; reason: string; actor: string; actor_id: string; decided_at: string }[]
}
export const reportReasons: Record<ReportReason, string> = { content: 'Неподходящий контент', harassment: 'Оскорбления или домогательства', fraud: 'Мошенничество', fake: 'Фейковая анкета', danger: 'Опасное поведение', other: 'Другое' }
export const reportTargets: Record<SafetyTarget, string> = { profile: 'Анкета', plan: 'План', match: 'Мэтч', chat: 'Переписка', message: 'Сообщение' }
export interface AccountDeletionPreview {
  policy_version: string
  can_delete: boolean
  reason: 'owner' | 'retention_policy' | null
  related_records: { kind: string; count: number }[]
  photo_count: number
  shared_erasure_enabled: boolean
  restorable: boolean
}

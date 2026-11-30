export type ErasureState = 'requested' | 'reviewing' | 'clarification' | 'escalated' | 'processing' | 'completed' | 'withdrawn'
export interface ErasureRequest {
  id: string; state: ErasureState; state_label: string; version: number
  created_at: string; updated_at: string; reason: string | null; completed_at: string | null
  hold_expires_at: string | null; can_withdraw: boolean; receipt_token: string | null
  contact_route: string
}
export interface ErasureListItem extends ErasureRequest { user_id: string; name: string }
export interface ErasureDetail extends ErasureListItem {
  erased: boolean; future_meetings: number; owner_protected: boolean; retained_profile_available: boolean
  related_records: { kind: string; count: number }[]
  history: { state: ErasureState; actor_id: string; at: string; reason: string | null }[]
  preview: { delete: string[]; retain: string[] }
}
export interface RetainedProfile {
  name: string; label: string; expires_at: string; photo_url: string | null
  profile: { name: string; age: number; bio: string; interest_ids: string[] } | null
}
export const erasureLabels: Record<ErasureState, string> = {
  requested: 'Заявка отправлена', reviewing: 'На рассмотрении', clarification: 'Требуется уточнение',
  escalated: 'Передана администратору', processing: 'Выполняется удаление', completed: 'Выполнено', withdrawn: 'Заявка отозвана',
}

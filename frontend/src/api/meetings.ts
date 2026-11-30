export interface Conditions { starts_at: string; time_zone: string; place: string; place_name?: string | null; place_address?: string | null }
export interface MeetingProposal { id: string; version: number; state: 'pending' | 'accepted' | 'rejected' | 'expired' | 'cancelled'; actor_side: 'author' | 'responder'; previous: Conditions; proposed: Conditions; expires_at: string; created_at: string }
export interface MeetingManagement {
  match_id: string; version: number; server_time: string; remaining_seconds: number; late_cancellation_seconds: number
  current: Conditions; original: Conditions; cancellation: { kind: 'late' | 'ordinary' | 'account_erasure'; at: string; actor_side: string; reason: string | null } | null
  allowed_actions: ('cancel' | 'cannot_attend' | 'propose' | 'accept_proposal' | 'decline_proposal')[]
  proposal: MeetingProposal | null
  events: { id: string; kind: string; actor_side: string; created_at: string; details: { previous?: Conditions; proposed?: Conditions; kind?: string } }[]
  next_cursor: string | null
}
export interface ProposalInput { expected_version: number; starts_at: string; time_zone: string; place_name: string; place_address: string }

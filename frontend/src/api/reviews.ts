import type { MeetingResult } from './feedback'
import type { MeetingManagement } from './meetings'
export interface ReviewSummary {
  survey_id: string; side: 'author' | 'responder'; match_id: string; plan_id: string; plan_title: string
  author: { id: string; name: string }; subject: { id: string; name: string }
  rating: number; has_comment?: boolean; submitted_at: string; meeting_starts_at: string; time_zone: string
  meeting_cancelled: boolean; result: MeetingResult; attention: boolean; version: number
}
export interface ReviewDetail extends ReviewSummary {
  comment: string | null; updated_at: string; place: string; note: string | null
  consent_version: string; consented_at: string
  reports: { id: string; state: string; reason_code: string }[]
  report_decisions?: { action: string; reason: string; decided_at: string }[]
  meeting_events: MeetingManagement['events']
  notes: { created_at: string; text: string; attention: string | null }[]
}
export interface ReviewPage { items: ReviewSummary[]; total: number; next_offset: number | null }

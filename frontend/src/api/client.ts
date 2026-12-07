import type { VerificationState, VerificationRequest, VerificationDetail, VerificationPage } from './verification'
import type { MeetingManagement, ProposalInput } from './meetings'
import type { ReviewDetail, ReviewPage } from './reviews'
import type { ErasureRequest, ErasureListItem, ErasureDetail, RetainedProfile } from './erasure'
import type { CheckedPlace, PlaceSelection, PlaceSearchResult } from '../types'
import type { CataloguePlace, CataloguePage, PlaceFields } from './places'
import { CATEGORY_CODES, INTEREST_CODES, resolvePlanCover } from '../data/catalogs'
import type { Plan, PlanInput, Profile, PublishedPlan, PlanResponse, PublicProfile, PairMatch, ResponseCapacity, MatchContact, ActivityPage, ActivityItem, ChatMessage, ChatState, MessagePage, ResponsePage } from '../types'
import type { CreationQuota } from '../lib/planRules'
import type { AccountDeletionPreview, BlockedUser, ReportDetail, ReportReason, SafetyContext, SafetyReport, SafetyTarget } from './safety'
import type { Experience, FeedbackInput, SurveyState } from './feedback'
import type { DialogPage, NavigationSummary } from '../types'
import type { AdminPeriod, AnalyticsReport, AdminPage, AdminUser, AdminPlan, AdminSystem } from './admin'
import type { AdminAccess, StaffRole, StaffMember, OffsetPage, AuditEntry, NotificationTask, EditorialIdea, EditorialFields } from './admin'

interface PhotoDTO { id: string; url: string }
interface ProfileDTO {
  photo_verified?: boolean
  user_id: string; name: string; age: number; gender_code: Profile['gender']
  preference_code: Profile['preference']; bio: string; photo: PhotoDTO
  interest_ids: string[]; version: number
}
export interface AccountDTO {
  user: { id: string; account_status: string }
  authorization: { method: 'telegram_init_data'; verified_at: string }
  csrf_token: string
  profile: ProfileDTO | null
}
interface PlanDTO {
  place_name?: string | null; place_address?: string | null; place_check_status?: Plan['placeCheckStatus']
  venue?: CheckedPlace | null; selected_place_id?: string | null; place_status?: Plan['placeStatus']
  id: string; author: { id: string; name: string }; title: string; category_code: string
  description: string; starts_at: string; time_zone: string; place: string
  publication_status: NonNullable<Plan['publicationStatus']>; moderation_status: NonNullable<Plan['moderation']>['status']
  created_at: string; version: number; image: string; own: boolean
  updated_at?: string; archived?: boolean
  allowed_actions?: ('edit' | 'cancel' | 'publish')[]
}
interface PublicProfileDTO { photo_verified?: boolean; name: string; age: number; bio: string; interests: string[]; photo: { url: string }; experience?: Experience }
interface ResponseDTO {
  interaction_restricted?: boolean; participant_unavailable?: boolean
  id: string; plan_id: string; plan: PlanDTO | null; status: PlanResponse['status']; version: number
  created_at: string; profile: PublicProfileDTO | null; match_id: string | null
  archived?: boolean
  display_status: PlanResponse['displayStatus']; decided_at?: string | null
  viewer_role: PlanResponse['viewerRole']
  history_context?: { plan_title: string; author_name: string; responder_name: string; responder_age: number | null; captured_at: string; source: 'response' | 'legacy' } | null
  match?: MatchDTO | null
}
interface MatchDTO {
  id: string; plan_id: string; title: string; image: string; starts_at: string; time_zone: string
  place: string; place_check_status?: Plan['placeCheckStatus']; created_at: string; participants: { role: 'author' | 'responder'; profile: PublicProfileDTO | null; deleted?: boolean; restricted?: boolean }[]
  unread_count?: number; archived?: boolean; meeting_cancelled?: boolean
  viewer_role: PairMatch['viewerRole']
}
interface MessageDTO { id: string; sequence: number; sender: 'self' | 'other'; text: string; created_at: string; client_id: string | null }
interface ChatDTO { match_id: string; last_sequence: number; last_read_sequence: number; other_last_read_sequence: number; unread_count: number; can_send: boolean; meeting_cancelled: boolean; archived: boolean }
export class ApiError extends Error {
  code: string
  status: number
  constructor(code: string, message: string, status = 0) { super(message); this.code = code; this.status = status }
}

const statusLabels: Record<NonNullable<Plan['publicationStatus']>, string> = {
  draft: 'Черновик', submitted: 'На проверке', published: 'Опубликован', closed: 'Закрыт', cancelled: 'Отменён',
}

function planFromDTO(dto: PlanDTO): PublishedPlan {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: dto.time_zone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(new Date(dto.starts_at))
  const part = (name: string) => parts.find(entry => entry.type === name)?.value ?? ''
  const category = Object.entries(CATEGORY_CODES).find(([, code]) => code === dto.category_code)?.[0]
  if (!category) throw new ApiError('PLAN_CATEGORY_UNKNOWN', 'Категория плана недоступна — обнови страницу')
  return {
    id: dto.id, author: dto.author, title: dto.title, category: category as Plan['category'],
    description: dto.description, place: dto.place, image: resolvePlanCover(dto.image), own: dto.own,
    date: `${part('year')}-${part('month')}-${part('day')}`, time: `${part('hour')}:${part('minute')}`,
    timeZone: dto.time_zone, startsAt: dto.starts_at, publicationStatus: dto.publication_status,
    label: statusLabels[dto.publication_status], published: dto.publication_status === 'published',
    createdAt: dto.created_at, serverVersion: dto.version,
    updatedAt: dto.updated_at, archived: dto.archived ?? false,
    allowedActions: dto.allowed_actions ?? [],
    placeName: dto.place_name, placeAddress: dto.place_address, placeCheckStatus: dto.place_check_status,
    venue: dto.venue, selectedPlaceId: dto.selected_place_id, placeStatus: dto.place_status,
    moderation: { status: dto.moderation_status, source: 'server' },
  }
}

function planFields(plan: PlanInput) {
  const date = new Date(`${plan.date}T${plan.time}:00`)
  const day = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
  const time = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  if (!Number.isFinite(date.getTime()) || day !== plan.date || time !== plan.time) {
    throw new ApiError('PLAN_TIME_INVALID', 'Это местное время не существует — выбери другое время встречи')
  }
  return {
    ...(plan.placeName != null && plan.placeAddress != null ? { place_name: plan.placeName.trim(), place_address: plan.placeAddress.trim() } : {}),
    ...(plan.selectedPlaceId !== undefined ? { selected_place_id: plan.selectedPlaceId } : {}),
    title: plan.title.trim(), category_code: CATEGORY_CODES[plan.category], description: plan.description.trim(),
    starts_at: date.toISOString(), time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone, place: plan.place.trim(),
  }
}

const configured = import.meta.env.VITE_API_BASE_URL?.trim()
const base = configured || (import.meta.env.DEV ? '/api/v1' : '')

export class ApiClient {
  ownModeration(): Promise<import('./moderationActions').OwnModeration> { return this.request('/me/moderation') }
  requestLegacyReview(value: import('./moderationActions').ModerationCommand): Promise<import('./moderationActions').OwnModeration> { return this.track(() => this.request('/me/moderation/legacy-review', { method: 'POST', body: JSON.stringify(value) })) }
  requestModerationReview(id: string, value: import('./moderationActions').ResolveCommand): Promise<import('./moderationActions').OwnModeration> { return this.track(() => this.request(`/me/moderation/${encodeURIComponent(id)}/review`, { method: 'POST', body: JSON.stringify(value) })) }
  moderationParticipant(id: string, plan?: string): Promise<import('./moderationActions').ModerationParticipant> { return this.request(`/admin/moderation/users/${encodeURIComponent(id)}${plan ? `?plan_id=${encodeURIComponent(plan)}` : ''}`) }
  moderationImpose(id: string, value: import('./moderationActions').ImposeCommand): Promise<import('./moderationActions').ModerationCase> { return this.track(() => this.request(`/admin/moderation/users/${encodeURIComponent(id)}/actions`, { method: 'POST', body: JSON.stringify(value) })) }
  moderationCase(id: string): Promise<import('./moderationActions').ModerationCase> { return this.request(`/admin/moderation/cases/${encodeURIComponent(id)}`) }
  moderationResolve(id: string, value: import('./moderationActions').ResolveCommand): Promise<import('./moderationActions').ModerationCase> { return this.track(() => this.request(`/admin/moderation/restrictions/${encodeURIComponent(id)}/resolve`, { method: 'POST', body: JSON.stringify(value) })) }
  moderationNotificationSettings(): Promise<{ enabled: boolean; version: number; bot_ready: boolean; bot_notifications_enabled: boolean }> { return this.request('/admin/notification-settings') }
  setModerationNotificationSettings(enabled: boolean, expected_version: number): Promise<{ enabled: boolean; version: number; bot_ready: boolean; bot_notifications_enabled: boolean }> { return this.request('/admin/notification-settings', { method: 'PUT', body: JSON.stringify({ enabled, expected_version }) }) }
  erasureRequest(): Promise<{ request: ErasureRequest | null }> { return this.request('/me/deletion-request') }
  createErasure(): Promise<{ request: ErasureRequest }> { return this.request('/me/deletion-request', { method: 'POST', body: JSON.stringify({ confirmed: true }) }) }
  erasureOwnAction(value: ErasureRequest, action: 'withdraw' | 'reply', reason = ''): Promise<{ request: ErasureRequest }> { return this.request(`/me/deletion-request/${value.id}/action`, { method: 'POST', body: JSON.stringify({ action, expected_version: value.version, reason }) }) }
  erasureStatus(token: string): Promise<{ request: ErasureRequest }> { return this.request('/account-deletion/status', { method: 'POST', body: JSON.stringify({ token }) }) }
  erasureQueue(state = '', offset = 0): Promise<{ items: ErasureListItem[]; next_offset: number | null; total: number }> { return this.request(`/admin/erasure-requests?${new URLSearchParams({ ...(state ? { state } : {}), offset: String(offset) })}`) }
  erasureDetail(id: string): Promise<ErasureDetail> { return this.request(`/admin/erasure-requests/${id}`) }
  erasureDecision(value: ErasureDetail, action: 'review' | 'clarify' | 'escalate' | 'execute', reason = ''): Promise<ErasureDetail | ErasureRequest> { return this.request(`/admin/erasure-requests/${value.id}/action`, { method: 'POST', body: JSON.stringify({ action, expected_version: value.version, reason, ...(action === 'execute' ? { confirm_user_id: value.user_id } : {}) }) }) }
  retainedProfile(id: string): Promise<RetainedProfile> { return this.request(`/admin/erasure-requests/${id}/retained-profile`) }
  meetingReviews(filters: Record<string, string>, offset = 0): Promise<ReviewPage> { const query = new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)), offset: String(offset) }); return this.request(`/admin/meeting-reviews?${query}`) }
  moderationQueue(kind: string, state: string, cursor?: string): Promise<import('./moderation').ModerationPage> { return this.request(`/admin/moderation/queue?${new URLSearchParams({ kind, state, ...(cursor ? { cursor } : {}) })}`) }
  meetingReview(surveyId: string, side: string): Promise<ReviewDetail> { return this.request(`/admin/meeting-reviews/${encodeURIComponent(surveyId)}/${encodeURIComponent(side)}`) }
  meetingReviewNote(value: ReviewDetail, attention: boolean, note: string): Promise<ReviewDetail> { return this.track(() => this.request(`/admin/meeting-reviews/${encodeURIComponent(value.survey_id)}/${value.side}/note`, { method: 'POST', body: JSON.stringify({ expected_version: value.version, attention, note: note.trim() }) })) }
  meetingDetails(id: string, cursor?: string): Promise<MeetingManagement> { return this.request(`/matches/${encodeURIComponent(id)}/meeting${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`) }
  meetingCommand(id: string, action: 'cancel' | 'cannot-attend', expected_version: number, reason?: string): Promise<MeetingManagement> { return this.track(() => this.request(`/matches/${encodeURIComponent(id)}/${action}`, { method: 'POST', body: JSON.stringify({ expected_version, reason }) })) }
  proposeMeeting(id: string, fields: ProposalInput): Promise<MeetingManagement> { return this.track(() => this.request(`/matches/${encodeURIComponent(id)}/proposals`, { method: 'POST', body: JSON.stringify(fields) })) }
  decideMeeting(id: string, proposalId: string, expected_version: number, decision: 'accept' | 'decline'): Promise<MeetingManagement> { return this.track(() => this.request(`/matches/${encodeURIComponent(id)}/proposals/${encodeURIComponent(proposalId)}/decision`, { method: 'POST', body: JSON.stringify({ expected_version, decision }) })) }
  withdrawResponse(id: string, expected_version: number): Promise<unknown> { return this.track(() => this.request(`/responses/${encodeURIComponent(id)}/withdraw`, { method: 'POST', body: JSON.stringify({ expected_version }) })) }
  verificationStatus(): Promise<VerificationState> { return this.request('/me/photo-verification') }
  verificationChallenge(version: string): Promise<VerificationRequest> { return this.track(() => this.request('/me/photo-verification/challenge', { method: 'POST', body: JSON.stringify({ consent_version: version, consent_accepted: true }) })) }
  verificationSubmit(id: string, file: File): Promise<VerificationRequest> { const body = new FormData(); body.append('file', file); return this.track(() => this.request(`/me/photo-verification/${encodeURIComponent(id)}/selfie`, { method: 'POST', body })) }
  verificationWithdraw(value: VerificationRequest): Promise<VerificationRequest> { return this.track(() => this.request(`/me/photo-verification/${encodeURIComponent(value.id)}/withdraw`, { method: 'POST', body: JSON.stringify({ expected_version: value.version }) })) }
  verificationQueue(state: string, offset = 0): Promise<VerificationPage> { return this.request(`/admin/photo-verifications?${new URLSearchParams({ state, offset: String(offset) })}`) }
  verificationDetail(id: string): Promise<VerificationDetail> { return this.request(`/admin/photo-verifications/${encodeURIComponent(id)}`) }
  verificationDecision(value: VerificationRequest, decision: string, reason_code?: string, comment?: string): Promise<VerificationRequest> { return this.track(() => this.request(`/admin/photo-verifications/${encodeURIComponent(value.id)}/decision`, { method: 'POST', body: JSON.stringify({ expected_version: value.version, decision, reason_code, comment }) })) }
  searchPlaces(query: string, signal?: AbortSignal): Promise<PlaceSearchResult> { return this.request(`/places/search?q=${encodeURIComponent(query)}`, { signal }) }
  resolvePlace(identity: string): Promise<PlaceSelection> { return this.track(() => this.request('/places/resolve', { method: 'POST', body: JSON.stringify({ provider_place_id: identity }) })) }
  proposePlace(fields: PlaceFields): Promise<PlaceSelection> { return this.track(() => this.request('/places/proposals', { method: 'POST', body: JSON.stringify(fields) })) }
  cataloguePlaces(state: string, q: string, offset: number): Promise<CataloguePage> { return this.request(`/admin/places?${new URLSearchParams({ ...(state ? { state } : {}), q, offset: String(offset) })}`) }
  cataloguePlace(id: string): Promise<CataloguePlace> { return this.request(`/admin/places/${id}`) }
  editCataloguePlace(place: CataloguePlace, fields: PlaceFields, reason: string, confirmed: boolean): Promise<CataloguePlace> { return this.track(() => this.request(`/admin/places/${place.id}`, { method: 'PUT', body: JSON.stringify({ ...fields, expected_version: place.version, reason, public_access_confirmed: confirmed }) })) }
  decideCataloguePlace(place: CataloguePlace, action: string, reason: string, confirmed: boolean): Promise<CataloguePlace> { return this.track(() => this.request(`/admin/places/${place.id}/decision`, { method: 'POST', body: JSON.stringify({ expected_version: place.version, action, reason, public_access_confirmed: confirmed }) })) }
  importCatalogue(csv: string, confirmed: boolean): Promise<{ created: number; skipped: number }> { return this.track(() => this.request('/admin/places/import', { method: 'POST', body: JSON.stringify({ csv, public_access_confirmed: confirmed }) })) }
  adminTeam(filters: Record<string, string>, cursor?: string): Promise<AdminPage<StaffMember>> { return this.request(`/admin/team?${new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)), ...(cursor ? { cursor } : {}) })}`) }
  adminRole(member: StaffMember, role: StaffRole, reason: string): Promise<{ changed: boolean }> { return this.track(() => this.request(`/admin/team/${encodeURIComponent(member.id)}/role`, { method: 'PUT', body: JSON.stringify({ role, version: member.version, confirm_user_id: member.id, reason }) })) }
  adminAudit(filters: Record<string, string>): Promise<OffsetPage<AuditEntry>> { return this.request(`/admin/audit?${new URLSearchParams(filters)}`) }
  adminNotifications(filters: Record<string, string>): Promise<OffsetPage<NotificationTask>> { return this.request(`/admin/notifications?${new URLSearchParams(filters)}`) }
  adminIdeas(filters: Record<string, string>): Promise<OffsetPage<EditorialIdea>> { return this.request(`/admin/inspiration?${new URLSearchParams(Object.fromEntries(Object.entries(filters).filter(([, value]) => value)))}`) }
  adminCreateIdea(id: string, fields: EditorialFields): Promise<EditorialIdea> { return this.track(() => this.request('/admin/inspiration', { method: 'POST', body: JSON.stringify({ id, ...fields }) })) }
  adminEditIdea(idea: EditorialIdea, fields: EditorialFields): Promise<EditorialIdea> { return this.track(() => this.request(`/admin/inspiration/${encodeURIComponent(idea.id)}`, { method: 'PUT', body: JSON.stringify({ ...fields, version: idea.version }) })) }
  adminIdeaCommand(idea: EditorialIdea, action: 'publish' | 'unpublish' | 'delete'): Promise<EditorialIdea | { deleted: boolean }> { return this.track(() => this.request(`/admin/inspiration/${encodeURIComponent(idea.id)}/command`, { method: 'POST', body: JSON.stringify({ action, version: idea.version, confirm_id: idea.id }) })) }
  adminIdeaPhoto(idea: EditorialIdea, file: File): Promise<EditorialIdea> { const body = new FormData(); body.set('file', file); return this.track(() => this.request(`/admin/inspiration/${encodeURIComponent(idea.id)}/photo?version=${idea.version}`, { method: 'POST', body })) }
  ideas(offset = 0): Promise<OffsetPage<EditorialIdea>> { return this.request(`/inspiration?offset=${offset}`) }
  idea(id: string): Promise<EditorialIdea> { return this.request(`/inspiration/${encodeURIComponent(id)}`) }
  mediaUrl(path: string | null): string { return !path ? '' : path.startsWith('/api/') ? new URL(path, new URL(base || '/api/v1', window.location.origin).origin).toString() : path }
  adminAnalytics(period: AdminPeriod): Promise<AnalyticsReport> { return this.request(`/admin/analytics?${new URLSearchParams({ ...period })}`) }
  adminExport(period: AdminPeriod): Promise<{ report: AnalyticsReport; csv: string; filename: string }> { return this.track(() => this.request('/admin/analytics/export', { method: 'POST', body: JSON.stringify(period) })) }
  adminUsers(filters: Record<string, string>, cursor?: string): Promise<AdminPage<AdminUser>> { return this.request(`/admin/users?${new URLSearchParams({ ...filters, ...(cursor ? { cursor } : {}) })}`) }
  adminUser(id: string): Promise<AdminUser> { return this.request(`/admin/users/${encodeURIComponent(id)}`) }
  adminPlans(filters: Record<string, string>, cursor?: string): Promise<AdminPage<AdminPlan>> { return this.request(`/admin/plans?${new URLSearchParams({ ...filters, ...(cursor ? { cursor } : {}) })}`) }
  adminPlan(id: string): Promise<AdminPlan> { return this.request(`/admin/plans/${encodeURIComponent(id)}`) }
  adminSystem(): Promise<AdminSystem> { return this.request('/admin/system') }
  trackPlanView(id: string): Promise<{ recorded: boolean }> { return this.track(() => this.request(`/plans/${encodeURIComponent(id)}/view`, { method: 'POST' })) }
  report(context: SafetyContext, reason_code: ReportReason, comment: string): Promise<SafetyReport> {
    return this.track(() => this.request('/reports', { method: 'POST', body: JSON.stringify({ ...context, reason_code, comment: comment.trim() || null }) }))
  }
  block(context: SafetyContext): Promise<{ id: string; blocked: boolean }> {
    return this.track(() => this.request('/me/blocks', { method: 'POST', body: JSON.stringify(context) }))
  }
  async blocks(): Promise<{ items: BlockedUser[] }> {
    const page = await this.request<{ items: BlockedUser[] }>('/me/blocks')
    const origin = new URL(base || '/api/v1', window.location.origin).origin
    return { items: page.items.map(item => ({ ...item, photo_url: item.photo_url ? new URL(item.photo_url, origin).toString() : null })) }
  }
  unblock(id: string): Promise<void> { return this.track(() => this.request(`/me/blocks/${encodeURIComponent(id)}`, { method: 'DELETE' })) }
  adminSession(): Promise<AdminAccess> { return this.request('/admin/session') }
  deletionPreview(): Promise<AccountDeletionPreview> { return this.request('/me/deletion-preview') }
  adminReports(state: string, target: string, cursor?: string, filters: { reason?: string; user?: string; plan?: string } = {}): Promise<{ items: SafetyReport[]; next_cursor: string | null }> {
    const params = new URLSearchParams()
    if (state) params.set('state', state)
    if (target) params.set('target_type', target as SafetyTarget)
    if (cursor) params.set('cursor', cursor)
    if (filters.reason) params.set('reason_code', filters.reason)
    if (filters.user) params.set('user_id', filters.user)
    if (filters.plan) params.set('plan_id', filters.plan)
    return this.request(`/admin/reports?${params}`)
  }
  adminReport(id: string): Promise<ReportDetail> { return this.request(`/admin/reports/${encodeURIComponent(id)}`) }
  adminDecision(id: string, action: 'dismiss' | 'hide_plan', reason: string): Promise<ReportDetail> {
    return this.track(() => this.request(`/admin/reports/${encodeURIComponent(id)}/decision`, { method: 'POST', body: JSON.stringify({ action, reason }) }))
  }
  reportPhotoUrl(id: string): string { return `${base}/admin/reports/${encodeURIComponent(id)}/photo` }
  private csrf = ''
  private authFlight: Promise<AccountDTO | null> | null = null
  private authRaw = ''
  private pending = new Set<Promise<unknown>>()
  private uploaded = new WeakMap<File, PhotoDTO>()
  hasSession = false
  private hadSession = false
  private credentialEpoch = 0
  userId: string | null = null

  private publicProfile(value: PublicProfileDTO | null): PublicProfile | null {
    if (!value) return null
    const origin = new URL(base || '/api/v1', window.location.origin).origin
    return { ...value, photoVerified: value.photo_verified ?? false, photo: value.photo?.url ? new URL(value.photo.url, origin).toString() : '' }
  }
  private responseFromDTO(value: ResponseDTO): PlanResponse {
    const history = value.history_context
    return { interactionRestricted: value.interaction_restricted ?? false, participantUnavailable: value.participant_unavailable ?? false, id: value.id, planId: value.plan_id, plan: value.plan ? planFromDTO(value.plan) : null,
      status: value.status, version: value.version, createdAt: value.created_at,
      displayStatus: value.display_status ?? value.status, decidedAt: value.decided_at ?? null,
      profile: this.publicProfile(value.profile), matchId: value.match_id, archived: value.archived ?? false,
      viewerRole: value.viewer_role, match: value.match ? this.matchFromDTO(value.match) : null,
      historyContext: history ? { planTitle: history.plan_title, authorName: history.author_name,
        responderName: history.responder_name, responderAge: history.responder_age, capturedAt: history.captured_at, source: history.source } : null }
  }
  private matchFromDTO(value: MatchDTO): PairMatch {
    return { id: value.id, planId: value.plan_id, title: value.title, image: resolvePlanCover(value.image), startsAt: value.starts_at,
      timeZone: value.time_zone, place: value.place, placeCheckStatus: value.place_check_status, createdAt: value.created_at,
      unreadCount: value.unread_count ?? 0, archived: value.archived ?? false, meetingCancelled: value.meeting_cancelled ?? false,
      viewerRole: value.viewer_role,
      participants: value.participants.map(p => ({ role: p.role, profile: this.publicProfile(p.profile), deleted: p.deleted ?? false, restricted: p.restricted ?? false })) }
  }

  async activity(scope: 'active' | 'archive', includeHidden: boolean, cursor?: string, planId?: string, view: 'all' | 'own' = 'all'): Promise<ActivityPage> {
    const page = await this.request<{ items: { key: string; kind: ActivityItem['kind']; plan_id: string; archived: boolean; hidden: boolean; plan: PlanDTO | null; response: ResponseDTO | null; match: MatchDTO | null; pending_response_count?: number; match_id?: string | null; history?: boolean }[]; next_cursor: string | null }>(`/me/activity?scope=${scope}&include_hidden=${includeHidden}&view=${view}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}${planId ? `&plan_id=${encodeURIComponent(planId)}` : ''}`)
    return { nextCursor: page.next_cursor, items: page.items.map(item => ({ key: item.key, kind: item.kind, planId: item.plan_id,
      archived: item.archived, hidden: item.hidden, plan: item.plan ? planFromDTO(item.plan) : null,
      response: item.response ? this.responseFromDTO(item.response) : null, match: item.match ? this.matchFromDTO(item.match) : null,
      pendingResponseCount: item.pending_response_count ?? 0, matchId: item.match_id ?? null, history: item.history ?? false })) }
  }
  async navigation(): Promise<NavigationSummary> {
    const value = await this.request<{ pending_responses: number; unread_messages: number; unread_dialogs: number }>('/me/navigation')
    return { pendingResponses: value.pending_responses, unreadMessages: value.unread_messages, unreadDialogs: value.unread_dialogs }
  }
  async dialogs(cursor?: string): Promise<DialogPage> {
    const page = await this.request<{ items: { match: MatchDTO; last_message: Pick<MessageDTO, 'text' | 'sender' | 'created_at'> | null; last_activity_at: string }[]; next_cursor: string | null }>(`/me/chats${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`)
    return { nextCursor: page.next_cursor, items: page.items.map(value => ({ match: this.matchFromDTO(value.match), lastActivityAt: value.last_activity_at,
      lastMessage: value.last_message ? { text: value.last_message.text, sender: value.last_message.sender, createdAt: value.last_message.created_at } : null })) }
  }
  archiveVisibility(planId: string, hidden: boolean): Promise<void> {
    return this.track(() => this.request(`/me/archive/${encodeURIComponent(planId)}/visibility`, { method: 'POST', body: JSON.stringify({ hidden }) }))
  }
  private chatFromDTO(value: ChatDTO): ChatState {
    return { matchId: value.match_id, lastSequence: value.last_sequence, lastReadSequence: value.last_read_sequence,
      otherLastReadSequence: value.other_last_read_sequence, unreadCount: value.unread_count, canSend: value.can_send,
      meetingCancelled: value.meeting_cancelled, archived: value.archived }
  }
  private messageFromDTO(value: MessageDTO): ChatMessage {
    return { id: value.id, sequence: value.sequence, sender: value.sender, text: value.text, createdAt: value.created_at, clientId: value.client_id }
  }
  async chat(id: string): Promise<ChatState> { return this.chatFromDTO(await this.request(`/matches/${encodeURIComponent(id)}/chat`)) }
  async messages(id: string, direction?: { before?: number; after?: number }): Promise<MessagePage> {
    const params = new URLSearchParams()
    if (direction?.before !== undefined) params.set('before', String(direction.before))
    if (direction?.after !== undefined) params.set('after', String(direction.after))
    const page = await this.request<{ items: MessageDTO[]; next_before: number | null; has_more: boolean }>(`/matches/${encodeURIComponent(id)}/messages?${params}`)
    return { items: page.items.map(value => this.messageFromDTO(value)), nextBefore: page.next_before, hasMore: page.has_more }
  }
  sendMessage(id: string, text: string, clientId: string): Promise<ChatMessage> {
    return this.track(async () => { const value = await this.request<{ message: MessageDTO }>(`/matches/${encodeURIComponent(id)}/messages`, { method: 'POST', body: JSON.stringify({ text, client_id: clientId }) }); return this.messageFromDTO(value.message) })
  }
  readChat(id: string, sequence: number): Promise<ChatState> {
    return this.track(async () => this.chatFromDTO(await this.request(`/matches/${encodeURIComponent(id)}/read`, { method: 'POST', body: JSON.stringify({ through_sequence: sequence }) })))
  }

  async plan(id: string): Promise<PublishedPlan> {
    const value = await this.request<{ plan: PlanDTO }>(`/plans/${encodeURIComponent(id)}`)
    return planFromDTO(value.plan)
  }
  async planAuthor(id: string): Promise<PublicProfile> {
    const value = await this.request<{ profile: PublicProfileDTO }>(`/plans/${encodeURIComponent(id)}/author`)
    return this.publicProfile(value.profile)!
  }
  async capacity(id: string): Promise<ResponseCapacity> {
    const value = await this.request<{ count: number; maximum: number; remaining: number; can_respond: boolean; own_response_id: string | null }>(`/plans/${encodeURIComponent(id)}/capacity`)
    return { count: value.count, maximum: value.maximum, remaining: value.remaining, canRespond: value.can_respond, ownResponseId: value.own_response_id }
  }
  async responses(direction: 'incoming' | 'outgoing'): Promise<PlanResponse[]> {
    const result: PlanResponse[] = []; let cursor: string | null = null
    const epoch = this.credentialEpoch
    do {
      if (epoch !== this.credentialEpoch || !this.userId) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился')
      const page: { items: ResponseDTO[]; next_cursor: string | null } = await this.request(`/me/responses?direction=${direction}&limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
      result.push(...page.items.map(value => this.responseFromDTO(value))); cursor = page.next_cursor
    } while (cursor)
    return result
  }
  async planResponses(planId: string, cursor?: string): Promise<ResponsePage> {
    const page = await this.request<{ items: ResponseDTO[]; next_cursor: string | null }>(`/plans/${encodeURIComponent(planId)}/responses?limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
    return { items: page.items.map(value => this.responseFromDTO(value)), nextCursor: page.next_cursor }
  }
  async matches(): Promise<PairMatch[]> {
    const result: PairMatch[] = []; let cursor: string | null = null
    const epoch = this.credentialEpoch
    do {
      if (epoch !== this.credentialEpoch || !this.userId) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился')
      const page: { items: MatchDTO[]; next_cursor: string | null } = await this.request(`/me/matches?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
      result.push(...page.items.map(value => this.matchFromDTO(value))); cursor = page.next_cursor
    } while (cursor)
    return result
  }
  sendResponse(plan: Plan, key: string): Promise<PlanResponse> {
    return this.track(async () => {
      const value = await this.request<{ response: ResponseDTO }>(`/plans/${plan.id}/responses`, {
        method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify({ expected_plan_version: plan.serverVersion }),
      })
      return this.responseFromDTO(value.response)
    })
  }
  decideResponse(response: PlanResponse, decision: 'accept' | 'decline'): Promise<PlanResponse> {
    return this.track(async () => {
      const value = await this.request<{ response: ResponseDTO }>(`/responses/${response.id}/decision`, {
        method: 'POST', body: JSON.stringify({ decision, expected_version: response.version }),
      })
      return this.responseFromDTO(value.response)
    })
  }
  async match(id: string): Promise<PairMatch> {
    const value = await this.request<{ match: MatchDTO }>(`/matches/${encodeURIComponent(id)}`)
    return this.matchFromDTO(value.match)
  }
  survey(id: string): Promise<SurveyState> { return this.request(`/matches/${encodeURIComponent(id)}/survey`) }
  saveFeedback(id: string, payload: FeedbackInput): Promise<SurveyState> {
    return this.track(() => this.request(`/matches/${encodeURIComponent(id)}/feedback`, { method: 'POST', body: JSON.stringify(payload) }))
  }
  impressions(id: string): Promise<import('./feedback').ImpressionState> { return this.request(`/matches/${id}/impressions`) }
  saveImpressions(id: string, options: string[]): Promise<import('./feedback').ImpressionState> { return this.track(() => this.request(`/matches/${id}/impressions`, { method: 'PUT', body: JSON.stringify({ options, consent_accepted: true, consent_version: 'positive-impressions-v1' }) })) }
  withdrawImpressions(id: string): Promise<import('./feedback').ImpressionState> { return this.track(() => this.request(`/matches/${id}/impressions`, { method: 'DELETE' })) }
  placeChecks(state: string, offset: number, identity?: string): Promise<import('./places').PlaceCheckPage> { return this.request(`/admin/place-checks?${new URLSearchParams({ ...(state ? { state } : {}), ...(identity ? { identity } : {}), offset: String(offset) })}`) }
  decidePlaceCheck(value: import('./places').PlaceCheck, decision: string, reason: string, evidence: boolean): Promise<import('./places').PlaceCheck> { return this.track(() => this.request(`/admin/place-checks/${value.id}/decision`, { method: 'POST', body: JSON.stringify({ expected_revision: value.revision, expected_version: value.version, decision, reason, evidence_confirmed: evidence }) })) }
  reliability(): Promise<Experience> { return this.request('/me/reliability') }
  async contact(id: string): Promise<MatchContact> {
    const value = await this.request<{ available: boolean; telegram_url: string | null; reason: string | null }>(`/matches/${encodeURIComponent(id)}/contact`)
    // Контакт — только безопасная публичная ссылка Telegram, без произвольных схем/параметров.
    const url = value.telegram_url && /^https:\/\/t\.me\/[A-Za-z][A-Za-z0-9_]{0,63}$/u.test(value.telegram_url) ? value.telegram_url : null
    return { available: value.available && !!url, telegramUrl: url, reason: value.reason }
  }

  private async request<T>(path: string, options: RequestInit = {}): Promise<T> {
    const epoch = this.credentialEpoch
    if (!base) throw new ApiError('API_NOT_CONFIGURED', 'Сервер пока не подключён')
    const target = new URL(`${base.replace(/\/$/, '')}${path}`, window.location.origin)
    if (window.location.protocol === 'https:' && target.protocol !== 'https:') {
      throw new ApiError('API_HTTPS_REQUIRED', 'Для API нужен HTTPS-адрес')
    }
    const headers = new Headers(options.headers)
    // Привязка окна к ранее подтверждённому сервером аккаунту. Это не авторизация:
    // сервер по-прежнему проверяет cookie/CSRF и лишь отклоняет несовпадение.
    if (this.userId) headers.set('X-Account-Context', this.userId)
    if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
    if (options.method && options.method !== 'GET' && this.csrf) headers.set('X-CSRF-Token', this.csrf)
    let response: Response
    const controller = new AbortController()
    const abort = () => controller.abort()
    options.signal?.addEventListener('abort', abort, { once: true })
    if (options.signal?.aborted) controller.abort()
    const timeout = setTimeout(abort, 10000)
    try { response = await fetch(target, { ...options, headers, signal: controller.signal, credentials: 'include', cache: 'no-store' }) }
    catch { throw new ApiError('NETWORK_ERROR', 'Не удалось связаться с сервером. Попробуй ещё раз') }
    finally { clearTimeout(timeout); options.signal?.removeEventListener('abort', abort) }
    if (response.status === 204) return undefined as T
    let payload: unknown
    try { payload = await response.json() } catch { throw new ApiError('API_UNAVAILABLE', 'Сервер недоступен. Проверь адрес API', response.status) }
    if (!response.ok) {
      const error = (payload as { error?: { code?: string; message?: string } })?.error
      if (response.status === 401 && epoch === this.credentialEpoch) { this.hasSession = false; this.csrf = ''; this.userId = null }
      throw new ApiError(error?.code ?? 'REQUEST_FAILED', error?.message ?? 'Не удалось выполнить запрос', response.status)
    }
    return payload as T
  }

  private track<T>(action: () => Promise<T>): Promise<T> {
    const task = action()
    this.pending.add(task)
    void task.then(() => this.pending.delete(task), () => this.pending.delete(task))
    return task
  }

  authenticate(getRaw: () => string): Promise<AccountDTO | null> {
    const raw = getRaw()
    if (this.authFlight && this.authRaw === raw) return this.authFlight
    const previous = this.authFlight
    const epoch = ++this.credentialEpoch
    this.userId = null; this.csrf = ''; this.hasSession = false
    const task = this.track(async () => {
      // Сериализация разных запусков: запоздалый Set-Cookie от A не перекроет B.
      if (previous) await previous.catch(() => undefined)
      // Один повтор на весь вход, только при временном сбое транспорта.
      // Подпись/срок, отказ в доступе, лимиты и смена аккаунта не повторяются.
      let retryAvailable = true
      const authRequest = async <T>(path: string, options: RequestInit = {}): Promise<T> => {
        try { return await this.request<T>(path, options) }
        catch (error) {
          const transient = error instanceof ApiError && (error.code === 'NETWORK_ERROR' || [502, 503, 504].includes(error.status))
          if (!retryAvailable || !transient || epoch !== this.credentialEpoch) throw error
          retryAvailable = false
          return this.request<T>(path, options)
        }
      }
      let account: AccountDTO
      // Cookie из другого Telegram-аккаунта не определяет пользователя запуска.
      try {
        account = raw
          ? await authRequest<AccountDTO>('/auth/telegram', { method: 'POST', body: JSON.stringify({ init_data: raw }) })
          : await authRequest<AccountDTO>('/me')
      }
      catch (error) {
        if (!raw && error instanceof ApiError && error.status === 401) return null
        throw error
      }
      if (raw) {
        // Set-Cookie может быть заблокирован браузером для стороннего API.
        // Проверяем сессию без чтения анкеты владельца старого cookie.
        let current: { user_id: string; csrf_token: string }
        try { current = await authRequest('/auth/csrf') }
        catch (error) {
          if (error instanceof ApiError && error.status === 401) throw new ApiError('SESSION_COOKIE_UNAVAILABLE', 'Не удалось сохранить сессию. Открой Mini App заново')
          throw error
        }
        if (current.user_id !== account.user.id) throw new ApiError('SESSION_CONTEXT_MISMATCH', 'Сессия другого аккаунта. Открой Mini App заново')
        account.csrf_token = current.csrf_token
      }
      this.hadSession = true
      if (epoch === this.credentialEpoch) {
        this.csrf = account.csrf_token; this.hasSession = true; this.userId = account.user.id
      }
      return account
    })
    this.authRaw = raw; this.authFlight = task
    const clear = () => { if (this.authFlight === task) { this.authFlight = null; this.authRaw = '' } }
    void task.then(clear, clear)
    return task
  }

  async idle(): Promise<void> {
    while (this.pending.size) await Promise.allSettled([...this.pending])
  }

  async logout(): Promise<void> {
    if (this.hadSession) {
      try {
        // Cookie мог сменить другой Telegram-запуск; завершаем текущую сессию.
        const current = await this.request<{ csrf_token: string }>('/auth/csrf')
        this.csrf = current.csrf_token
        await this.request('/auth/logout', { method: 'POST' })
      }
      catch (error) { if (!(error instanceof ApiError) || error.status !== 401) throw error }
    }
    this.clear()
  }

  clear() { this.credentialEpoch++; this.userId = null; this.csrf = ''; this.hasSession = false; this.hadSession = false; this.uploaded = new WeakMap() }

  profile(dto: ProfileDTO | null): Profile | null {
    if (!dto) return null
    const apiOrigin = new URL(base || '/api/v1', window.location.origin).origin
    return {
      photoVerified: dto.photo_verified ?? false, userId: dto.user_id, photoId: dto.photo.id, serverVersion: dto.version,
      name: dto.name, age: String(dto.age), gender: dto.gender_code,
      preference: dto.preference_code, bio: dto.bio,
      photo: new URL(dto.photo.url, apiOrigin).toString(),
      interests: dto.interest_ids.map(id => INTEREST_CODES[id] ?? id),
    }
  }

  saveProfile(profile: Profile, file?: File | null): Promise<Profile> {
    const epoch = this.credentialEpoch, userId = this.userId
    const sameActor = () => {
      if (!userId || epoch !== this.credentialEpoch || this.userId !== userId) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился. Открой анкету заново')
    }
    return this.track(async () => {
      sameActor()
      let photoId = profile.photoId
      if (file) {
        let uploaded = this.uploaded.get(file)
        if (!uploaded) {
          const form = new FormData(); form.append('file', file)
          uploaded = await this.request<PhotoDTO>('/me/photos', { method: 'POST', body: form })
          sameActor()
          this.uploaded.set(file, uploaded)
        }
        photoId = uploaded.id
      }
      if (!photoId) throw new ApiError('PHOTO_REQUIRED', 'Выбери свою фотографию')
      const interests = profile.interests.map(title => Object.keys(INTEREST_CODES).find(code => INTEREST_CODES[code] === title))
      if (interests.some(value => !value)) throw new ApiError('INTEREST_INVALID', 'Выбери интересы из списка')
      sameActor()
      const result = await this.request<{ profile: ProfileDTO }>('/me/profile', {
        method: 'PUT', body: JSON.stringify({
          expected_version: profile.serverVersion ?? 0, name: profile.name, age: Number(profile.age),
          gender_code: profile.gender, preference_code: profile.preference, bio: profile.bio,
          photo_id: photoId, interest_ids: interests,
        }),
      })
      return this.profile(result.profile)!
    })
  }

  deleteAccount(expectedUserId: string): Promise<{ deleted: boolean; media_cleanup_pending: boolean }> {
    return this.track(async () => {
      if (this.userId !== expectedUserId) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился. Открой анкету заново')
      const result = await this.request<{ deleted: boolean; media_cleanup_pending: boolean }>('/me', { method: 'DELETE' })
      this.clear()
      return result
    })
  }

  async plans(own: boolean): Promise<PublishedPlan[]> {
    const epoch = this.credentialEpoch, userId = this.userId
    const result: PublishedPlan[] = []
    let cursor: string | null = null
    do {
      if (!userId || epoch !== this.credentialEpoch) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился')
      const page: { items: PlanDTO[]; next_cursor: string | null } = await this.request(
        `${own ? '/me/plans' : '/plans'}?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
      )
      result.push(...page.items.map(planFromDTO)); cursor = page.next_cursor
    } while (cursor)
    return result
  }

  async quota(): Promise<CreationQuota> {
    const dto = await this.request<{ used: number; remaining: number; maximum: number; day: string; time_zone: string }>('/me/quotas')
    return { used: dto.used, remaining: dto.remaining, maximum: dto.maximum, day: dto.day, timeZone: dto.time_zone, ready: true }
  }

  createPlan(plan: PlanInput, key: string): Promise<PublishedPlan> {
    return this.track(async () => {
      const result = await this.request<{ plan: PlanDTO }>('/plans', {
        method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify(planFields(plan)),
      })
      return planFromDTO(result.plan)
    })
  }

  editPlan(plan: Plan, fields: PlanInput): Promise<PublishedPlan> {
    return this.track(async () => {
      const result = await this.request<{ plan: PlanDTO }>(`/plans/${plan.id}`, {
        method: 'PATCH', body: JSON.stringify({ ...planFields(fields), expected_version: plan.serverVersion }),
      })
      return planFromDTO(result.plan)
    })
  }

  planCommand(plan: Plan, command: 'publish' | 'cancel'): Promise<PublishedPlan> {
    return this.track(async () => {
      const result = await this.request<{ plan: PlanDTO }>(`/plans/${plan.id}/${command}`, {
        method: 'POST', body: JSON.stringify({ expected_version: plan.serverVersion }),
      })
      return planFromDTO(result.plan)
    })
  }
}

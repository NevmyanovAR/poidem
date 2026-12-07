export type Gender = 'woman' | 'man' | 'other'
export type Preference = 'women' | 'men' | 'any'
export type Category = 'Все планы' | 'Искусство' | 'Кофе и еда' | 'Прогулки' | 'Впечатления' | 'Спорт'

// A verified state may only come from an authenticated backend response.
export type AuthorizationState =
  | { status: 'unverified'; code?: string }
  | { status: 'checking' }
  | { status: 'verified'; userId: string; verifiedAt: string }
  | { status: 'error'; message: string; code?: string; httpStatus?: number }

// The two moderation stages are deliberately unspecified until product clarification.
export interface ModerationState {
  status: 'not_submitted' | 'pending' | 'approved' | 'rejected' | 'blocked'
  source: 'local_text' | 'server'
  reason?: string
}

export interface Profile {
  userId?: string
  photoVerified?: boolean
  photoId?: string
  serverVersion?: number
  name: string
  age: string
  gender: Gender | ''
  preference: Preference | ''
  photo: string
  bio: string
  interests: string[]
}

export interface PlaceCandidate {
  provider: string; provider_place_id: string; name: string; address: string
  latitude: number | null; longitude: number | null; category: string; category_label: string
  city?: string | null; status?: 'pending' | 'approved' | 'rejected' | 'hidden' | null
  catalogue_version?: number | null; moderation_reason?: string | null
}
export interface CheckedPlace extends PlaceCandidate { checked_at: string | null; policy_version: string }
export interface PlaceSelection { selection_id: string; place: CheckedPlace }
export interface PlaceSearchResult { items: PlaceCandidate[]; attribution: string }

export interface Plan {
  id: string
  title: string
  category: Exclude<Category, 'Все планы'>
  date: string
  time: string
  place: string
  venue?: CheckedPlace | null
  placeName?: string | null
  placeAddress?: string | null
  placeCheckStatus?: 'pending' | 'confirmed' | 'unconfirmed'
  selectedPlaceId?: string | null
  placeStatus?: 'legacy' | 'unselected' | 'catalogue' | 'pending' | 'rejected' | 'hidden'
  description: string
  image: string
  label: string
  own?: boolean
  published?: boolean
  createdAt?: string
  moderation?: ModerationState
  serverVersion?: number
  publicationStatus?: 'draft' | 'submitted' | 'published' | 'closed' | 'cancelled'
  startsAt?: string
  timeZone?: string
  updatedAt?: string
  archived?: boolean
  allowedActions?: ('edit' | 'cancel' | 'publish')[]
}

export type PlanInput = Pick<Plan, 'title' | 'category' | 'date' | 'time' | 'place' | 'description' | 'selectedPlaceId' | 'placeName' | 'placeAddress'>

export interface PublicProfile {
  photoVerified?: boolean
  name: string; age: number; bio: string; interests: string[]; photo: string
  experience?: import('./api/feedback').Experience
}
export interface PlanResponse {
  interactionRestricted?: boolean; participantUnavailable?: boolean
  id: string; planId: string; plan: PublishedPlan | null
  status: 'waiting' | 'accepted' | 'rejected' | 'closed'
  displayStatus: 'waiting' | 'accepted' | 'rejected' | 'closed' | 'expired' | 'cancelled' | 'unavailable' | 'withdrawn' | 'participant_erased'
  decidedAt: string | null
  version: number; createdAt: string; profile: PublicProfile | null; matchId: string | null
  archived?: boolean
  viewerRole: 'author' | 'responder'
  historyContext: { planTitle: string; authorName: string; responderName: string; responderAge: number | null; capturedAt: string; source: 'response' | 'legacy' } | null
  match: PairMatch | null
}
export interface ResponsePage { items: PlanResponse[]; nextCursor: string | null }
export interface PairMatch {
  id: string; planId: string; title: string; image: string; startsAt: string
  timeZone: string; place: string; placeCheckStatus?: Plan['placeCheckStatus']; createdAt: string
  participants: { role: 'author' | 'responder'; profile: PublicProfile | null; deleted?: boolean; restricted?: boolean }[]
  unreadCount: number; archived: boolean; meetingCancelled: boolean
  viewerRole: 'author' | 'responder'
}
export interface ResponseCapacity {
  count: number; maximum: number; remaining: number; canRespond: boolean; ownResponseId: string | null
}
export interface MatchContact { available: boolean; telegramUrl: string | null; reason: string | null }

export interface ChatMessage { id: string; sequence: number; sender: 'self' | 'other'; text: string; createdAt: string; clientId: string | null }
export interface ChatState { matchId: string; lastSequence: number; lastReadSequence: number; otherLastReadSequence: number; unreadCount: number; canSend: boolean; meetingCancelled: boolean; archived: boolean }
export interface MessagePage { items: ChatMessage[]; nextBefore: number | null; hasMore: boolean }
export interface ActivityItem { key: string; kind: 'plan' | 'incoming' | 'outgoing' | 'match'; planId: string; archived: boolean; hidden: boolean; plan: PublishedPlan | null; response: PlanResponse | null; match: PairMatch | null; pendingResponseCount: number; matchId: string | null; history: boolean }
export interface ActivityPage { items: ActivityItem[]; nextCursor: string | null }
export interface NavigationSummary { pendingResponses: number; unreadMessages: number; unreadDialogs: number }
export interface Dialog { match: PairMatch; lastMessage: Pick<ChatMessage, 'text' | 'sender' | 'createdAt'> | null; lastActivityAt: string }
export interface DialogPage { items: Dialog[]; nextCursor: string | null }

// Only a verified server response may supply published plans and public author data.
export interface PublishedPlan extends Plan {
  author: { id: string; name: string }
}

export interface AppState {
  profile: Profile | null
  ownPlans: Plan[]
}

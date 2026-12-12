import { FOREGROUND_REFRESH } from '../lib/autoRefresh'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ApiClient, ApiError } from '../api/client'
import { getTelegramInitData } from '../lib/telegram'
import type { CreationQuota } from '../lib/planRules'
import { emptyState } from './model'
import { clearLegacyData } from '../lib/legacyStorage'
import type { AuthorizationState, AppState, Profile, PublishedPlan, PlanResponse } from '../types'
import { AppContext } from './context'
import type { AppContextValue } from './context'
import type { NavigationSummary } from '../types'

const unavailableQuota = (): CreationQuota => ({ maximum: 3, used: 0, remaining: 0, day: '', timeZone: 'Europe/Moscow', ready: false })

export function ApiProvider({ children }: { children: ReactNode }) {
  const [client] = useState(() => new ApiClient())
  const [data, setData] = useState<AppState>(emptyState)
  const [authorization, setAuthorization] = useState<AuthorizationState>({ status: 'checking' })
  const [busy, setBusy] = useState(false)
  const writeFlight = useRef(false)
  const [profileError, setProfileError] = useState('')
  const [toast, setToast] = useState('')
  const [dailyQuota, setDailyQuota] = useState<CreationQuota>(unavailableQuota)
  const [plansLoading, setPlansLoading] = useState(false)
  const [plansError, setPlansError] = useState('')
  const [planError, setPlanError] = useState('')
  const [incomingResponses, setIncomingResponses] = useState<PlanResponse[]>([])
  const [outgoingResponses, setOutgoingResponses] = useState<PlanResponse[]>([])
  const [connectionsLoading, setConnectionsLoading] = useState(false)
  const [connectionsError, setConnectionsError] = useState('')
  const [navigationSummary, setNavigationSummary] = useState<NavigationSummary | null>(null)
  const [activityRevision, setActivityRevision] = useState(0)
  const active = useRef(false)
  const closing = useRef(false)
  const autoAuthDisabled = useRef(false)
  const lastLaunch = useRef('')
  const authEpoch = useRef(0)
  const verificationGeneration = useRef(0)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const refreshFlight = useRef<{ epoch: number; task: Promise<void> } | null>(null)
  const connectionFlight = useRef<{ epoch: number; task: Promise<void> } | null>(null)
  const navigationFlight = useRef<{ epoch: number; task: Promise<void> } | null>(null)
  const refreshNavigation = useCallback((epoch = authEpoch.current): Promise<void> => {
    if (!client.hasSession || closing.current) return Promise.resolve()
    if (navigationFlight.current?.epoch === epoch) return navigationFlight.current.task
    const task = (async () => {
      try {
        const summary = await client.navigation()
        if (active.current && !closing.current && epoch === authEpoch.current) setNavigationSummary(summary)
      } catch (error) {
        // Не показываем устаревшие/выдуманные числа при недоступности сервера.
        if (active.current && epoch === authEpoch.current && !closing.current) {
          setNavigationSummary(null)
          if (error instanceof ApiError && (error.status === 401 || error.code === 'AUTH_CONTEXT_CHANGED')) {
            setData(emptyState()); setIncomingResponses([]); setOutgoingResponses([])
            setDailyQuota(unavailableQuota()); setAuthorization({ status: 'unverified', code: error instanceof ApiError ? error.code : undefined })
          }
        }
      }
    })()
    navigationFlight.current = { epoch, task }
    const clear = () => { if (navigationFlight.current?.task === task) navigationFlight.current = null }
    void task.then(clear, clear)
    return task
  }, [client])
  const navigationChanged = useCallback(async () => {
    const epoch = authEpoch.current
    // Старый запрос мог начаться до mark_read/решения; после него нужен свежий снимок.
    if (navigationFlight.current?.epoch === epoch) await navigationFlight.current.task
    if (active.current && epoch === authEpoch.current && !closing.current) await refreshNavigation(epoch)
  }, [refreshNavigation])
  useEffect(() => {
    if (authorization.status !== 'verified') return
    const refresh = () => { if (document.visibilityState === 'visible') { void refreshNavigation(); window.dispatchEvent(new Event(FOREGROUND_REFRESH)) } }
    refresh()
    const interval = window.setInterval(refresh, 30000)
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => { window.clearInterval(interval); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh) }
  }, [authorization.status, refreshNavigation])
  const refreshConnections = useCallback((epoch = authEpoch.current): Promise<void> => {
    if (!active.current || epoch !== authEpoch.current || !client.hasSession || closing.current) return Promise.resolve()
    if (connectionFlight.current?.epoch === epoch) return connectionFlight.current.task
    const task = (async () => {
      setConnectionsLoading(true); setConnectionsError('')
      try {
        const [incoming, outgoing] = await Promise.all([client.responses('incoming'), client.responses('outgoing')])
        if (!active.current || closing.current || epoch !== authEpoch.current) return
        setIncomingResponses(incoming); setOutgoingResponses(outgoing)
      } catch (error) {
        if (!active.current || closing.current || epoch !== authEpoch.current) return
        setConnectionsError(error instanceof Error ? error.message : 'Не удалось загрузить отклики')
        if (error instanceof ApiError && (error.status === 401 || error.code === 'AUTH_CONTEXT_CHANGED')) {
          setIncomingResponses([]); setOutgoingResponses([])
          setAuthorization({ status: 'unverified', code: error instanceof ApiError ? error.code : undefined })
        }
      } finally { if (active.current && epoch === authEpoch.current) setConnectionsLoading(false) }
    })()
    connectionFlight.current = { epoch, task }
    const clear = () => { if (connectionFlight.current?.task === task) connectionFlight.current = null }
    void task.then(clear, clear)
    return task
  }, [client])
  const refreshPlans = useCallback((epoch = authEpoch.current): Promise<void> => {
    if (!active.current || epoch !== authEpoch.current || !client.hasSession || closing.current) return Promise.resolve()
    if (refreshFlight.current?.epoch === epoch) return refreshFlight.current.task
    const task = (async () => {
      setPlansLoading(true); setPlansError('')
      try {
        const [own, quota] = await Promise.all([client.plans(true), client.quota()])
        if (!active.current || closing.current || epoch !== authEpoch.current) return
        setData(current => ({ ...current, ownPlans: own }))
        setDailyQuota(quota)
      } catch (error) {
        if (!active.current || closing.current || epoch !== authEpoch.current) return
        setPlansError(error instanceof Error ? error.message : 'Не удалось загрузить планы')
        setDailyQuota(unavailableQuota())
        if (error instanceof ApiError && error.status === 401) {
          setData(emptyState()); setAuthorization({ status: 'unverified', code: error instanceof ApiError ? error.code : undefined })
        }
      } finally { if (active.current && epoch === authEpoch.current) setPlansLoading(false) }
    })()
    refreshFlight.current = { epoch, task }
    const clear = () => { if (refreshFlight.current?.task === task) refreshFlight.current = null }
    void task.then(clear, clear)
    return task
  }, [client])
  function notify(text: string) {
    clearTimeout(timer.current); setToast(text)
    timer.current = setTimeout(() => setToast(''), 4500)
  }
  function report(error: unknown) {
    if (!active.current || closing.current) return
    if (error instanceof ApiError && error.status === 401) {
      setData(emptyState()); setDailyQuota(unavailableQuota()); setAuthorization({ status: 'unverified', code: error instanceof ApiError ? error.code : undefined })
    }
    notify(error instanceof Error ? error.message : 'Не удалось выполнить запрос')
  }
  async function authenticate(force = false) {
    if (closing.current) return
    const raw = getTelegramInitData()
    if (!raw && !force) { setAuthorization({ status: 'unverified' }); return }
    if (raw && raw === lastLaunch.current && client.hasSession && !force) return
    lastLaunch.current = raw
    const epoch = ++authEpoch.current
    setData(emptyState())
    setPlansLoading(false); setConnectionsLoading(false)
    setIncomingResponses([]); setOutgoingResponses([]); setConnectionsError('')
    setDailyQuota(unavailableQuota()); setPlansError(''); setPlanError('')
    setNavigationSummary(null); setAuthorization({ status: 'checking' })
    try {
      const result = await client.authenticate(() => raw)
      if (!active.current || closing.current || epoch !== authEpoch.current) return
      setData(current => ({ ...current, profile: result ? client.profile(result.profile) : null }))
      setAuthorization(result
        ? { status: 'verified', userId: result.user.id, verifiedAt: result.authorization.verified_at }
        : { status: 'unverified' })
    } catch (error) {
      if (!active.current || closing.current || epoch !== authEpoch.current) return
      setData(emptyState())
      setAuthorization({ status: 'error', message: error instanceof Error ? error.message : 'Вход недоступен', code: error instanceof ApiError ? error.code : undefined, httpStatus: error instanceof ApiError ? error.status : undefined })
    }
  }
  useEffect(() => {
    clearLegacyData()
    active.current = true
    queueMicrotask(() => { if (active.current && !closing.current) void authenticate() })
    const ready = () => { if (getTelegramInitData() && !closing.current && !autoAuthDisabled.current) void authenticate() }
    window.addEventListener('poidem:telegram-ready', ready)
    return () => {
      active.current = false; clearTimeout(timer.current)
      window.removeEventListener('poidem:telegram-ready', ready)
    }
    // authenticate замкнут на один client; данные не берутся из localStorage.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client])

  const verifiedUser = authorization.status === 'verified' ? authorization.userId : null
  const readConnection = useCallback(async <T,>(operation: () => Promise<T>): Promise<T> => {
    const epoch = authEpoch.current
    // A 401 clears the client before React unmounts the previous account's effects.
    if (!verifiedUser || client.userId !== verifiedUser || closing.current) throw new ApiError('AUTH_REQUIRED', 'Сначала войди через Telegram')
    let result: T
    try { result = await operation() }
    catch (error) {
      if (epoch === authEpoch.current && error instanceof ApiError && (error.status === 401 || error.code === 'AUTH_CONTEXT_CHANGED')) {
        setData(emptyState()); setIncomingResponses([]); setOutgoingResponses([])
        setDailyQuota(unavailableQuota()); setAuthorization({ status: 'unverified', code: error instanceof ApiError ? error.code : undefined })
      }
      throw error
    }
    if (!active.current || closing.current || epoch !== authEpoch.current || client.userId !== verifiedUser) throw new ApiError('AUTH_CONTEXT_CHANGED', 'Аккаунт сменился')
    return result
  }, [verifiedUser, client])
  const meeting = useMemo<AppContextValue['meeting']>(() => ({
    meetingDetails: (...args) => readConnection(() => client.meetingDetails(...args)),
    meetingCommand: (...args) => readConnection(() => client.meetingCommand(...args)),
    proposeMeeting: (...args) => readConnection(() => client.proposeMeeting(...args)),
    decideMeeting: (...args) => readConnection(() => client.decideMeeting(...args)),
    withdrawResponse: (...args) => readConnection(() => client.withdrawResponse(...args)),
    impressions: id => readConnection(() => client.impressions(id)),
    saveImpressions: (...args) => readConnection(() => client.saveImpressions(...args)),
    withdrawImpressions: id => readConnection(() => client.withdrawImpressions(id)),
    survey: id => readConnection(() => client.survey(id)),
    saveFeedback: (...args) => readConnection(() => client.saveFeedback(...args)),
    reliability: () => readConnection(() => client.reliability()),
  }), [client, readConnection])
  const admin = useMemo<AppContextValue['admin']>(() => ({
    requestLegacyReview: (...args) => readConnection(() => client.requestLegacyReview(...args)),
    ownModeration: (...args) => readConnection(() => client.ownModeration(...args)),
    requestModerationReview: (...args) => readConnection(() => client.requestModerationReview(...args)),
    moderationParticipant: (...args) => readConnection(() => client.moderationParticipant(...args)),
    moderationImpose: (...args) => readConnection(() => client.moderationImpose(...args)),
    moderationCase: (...args) => readConnection(() => client.moderationCase(...args)),
    moderationResolve: (...args) => readConnection(() => client.moderationResolve(...args)),
    moderationQueue: (...args) => readConnection(() => client.moderationQueue(...args)),
    meetingReviews: (...args) => readConnection(() => client.meetingReviews(...args)),
    meetingReview: (...args) => readConnection(() => client.meetingReview(...args)),
    meetingReviewNote: (...args) => readConnection(() => client.meetingReviewNote(...args)),
    adminTeam: (...args) => readConnection(() => client.adminTeam(...args)),
    adminRole: (...args) => readConnection(() => client.adminRole(...args)),
    adminAudit: filters => readConnection(() => client.adminAudit(filters)),
    adminNotifications: filters => readConnection(() => client.adminNotifications(filters)),
    adminIdeas: filters => readConnection(() => client.adminIdeas(filters)),
    adminCreateIdea: (...args) => readConnection(() => client.adminCreateIdea(...args)),
    adminEditIdea: (...args) => readConnection(() => client.adminEditIdea(...args)),
    adminIdeaCommand: (...args) => readConnection(() => client.adminIdeaCommand(...args)),
    adminIdeaPhoto: (...args) => readConnection(() => client.adminIdeaPhoto(...args)),
    mediaUrl: path => client.mediaUrl(path),
    adminAnalytics: period => readConnection(() => client.adminAnalytics(period)),
    adminExport: period => readConnection(() => client.adminExport(period)),
    adminUsers: (...args) => readConnection(() => client.adminUsers(...args)),
    adminUser: id => readConnection(() => client.adminUser(id)),
    adminPlans: (...args) => readConnection(() => client.adminPlans(...args)),
    adminPlan: id => readConnection(() => client.adminPlan(id)),
    adminSystem: () => readConnection(() => client.adminSystem()),
  }), [client, readConnection])
  const editorial = useMemo<AppContextValue['editorial']>(() => ({ ideas: offset => client.ideas(offset), idea: id => client.idea(id), mediaUrl: path => client.mediaUrl(path) }), [client])
  const verification = useMemo<AppContextValue['verification']>(() => ({
    verificationStatus: async () => { const turn = verificationGeneration.current; const result = await readConnection(() => client.verificationStatus()); if (turn === verificationGeneration.current) setData(current => current.profile && current.profile.photoId === result.photo_id ? { ...current, profile: { ...current.profile, photoVerified: result.photo_verified } } : current); return result },
    verificationChallenge: version => readConnection(() => client.verificationChallenge(version)),
    verificationSubmit: (...args) => readConnection(() => client.verificationSubmit(...args)),
    verificationWithdraw: async entry => { verificationGeneration.current++; const result = await readConnection(() => client.verificationWithdraw(entry)); setData(current => current.profile ? { ...current, profile: { ...current.profile, photoVerified: false } } : current); return result },
    verificationQueue: (...args) => readConnection(() => client.verificationQueue(...args)),
    verificationDetail: id => readConnection(() => client.verificationDetail(id)),
    verificationDecision: (...args) => readConnection(() => client.verificationDecision(...args)),
    mediaUrl: path => client.mediaUrl(path),
  }), [client, readConnection])
  const places = useMemo<AppContextValue['places']>(() => ({
    placeChecks: (...args) => readConnection(() => client.placeChecks(...args)),
    decidePlaceCheck: (...args) => readConnection(() => client.decidePlaceCheck(...args)),
    searchPlaces: (...args) => readConnection(() => client.searchPlaces(...args)),
    resolvePlace: id => readConnection(() => client.resolvePlace(id)),
    proposePlace: fields => readConnection(() => client.proposePlace(fields)),
    cataloguePlaces: (...args) => readConnection(() => client.cataloguePlaces(...args)),
    cataloguePlace: id => readConnection(() => client.cataloguePlace(id)),
    editCataloguePlace: (...args) => readConnection(() => client.editCataloguePlace(...args)),
    decideCataloguePlace: (...args) => readConnection(() => client.decideCataloguePlace(...args)),
    importCatalogue: (...args) => readConnection(() => client.importCatalogue(...args)),
  }), [client, readConnection])
  const trackPlanView = useCallback((id: string) => readConnection(() => client.trackPlanView(id)), [client, readConnection])
  const erasure = useMemo<AppContextValue['erasure']>(() => ({
    erasureRequest: () => readConnection(() => client.erasureRequest()),
    createErasure: () => readConnection(() => client.createErasure()),
    erasureOwnAction: (...args) => readConnection(() => client.erasureOwnAction(...args)),
    erasureStatus: token => client.erasureStatus(token),
    erasureQueue: (...args) => readConnection(() => client.erasureQueue(...args)),
    erasureDetail: id => readConnection(() => client.erasureDetail(id)),
    erasureDecision: async (...args) => {
      const result = await readConnection(() => client.erasureDecision(...args))
      if (!('user_id' in result)) {
        // Исполнитель удалил собственный аккаунт: сервер уже отозвал его сессии.
        authEpoch.current++; autoAuthDisabled.current = true; client.clear()
        clearLegacyData(true)
        setData(emptyState()); setDailyQuota(unavailableQuota())
        setIncomingResponses([]); setOutgoingResponses([])
        setNavigationSummary(null); setAuthorization({ status: 'unverified' })
      }
      return result
    },
    retainedProfile: id => readConnection(() => client.retainedProfile(id)),
    mediaUrl: path => client.mediaUrl(path),
  }), [client, readConnection])
  const safety = useMemo<AppContextValue['safety']>(() => ({
    moderationNotificationSettings: () => readConnection(() => client.moderationNotificationSettings()),
    setModerationNotificationSettings: (...args) => readConnection(() => client.setModerationNotificationSettings(...args)),
    deletionPreview: () => readConnection(() => client.deletionPreview()),
    report: (...args) => readConnection(() => client.report(...args)),
    block: async (...args) => {
      const result = await readConnection(() => client.block(...args))
      setActivityRevision(value => value + 1)
      return result
    },
    blocks: () => readConnection(() => client.blocks()),
    unblock: id => readConnection(() => client.unblock(id)),
    adminSession: () => readConnection(() => client.adminSession()),
    adminReports: (...args) => readConnection(() => client.adminReports(...args)),
    adminReport: id => readConnection(() => client.adminReport(id)),
    adminDecision: (...args) => readConnection(() => client.adminDecision(...args)),
    reportPhotoUrl: id => client.reportPhotoUrl(id),
  }), [client, readConnection])
  const loadPlan = useCallback((id: string) => readConnection(() => client.plan(id)), [client, readConnection])
  const loadCatalogue = useCallback(() => readConnection(async () => {
    const catalogue = await client.plans(false)
    return catalogue.filter(plan => !plan.own && plan.author.id !== client.userId && plan.publicationStatus === 'published' && ['not_submitted', 'approved'].includes(plan.moderation?.status ?? ''))
  }), [client, readConnection])
  const loadAuthor = useCallback((id: string) => readConnection(() => client.planAuthor(id)), [client, readConnection])
  const loadCapacity = useCallback((id: string) => readConnection(() => client.capacity(id)), [client, readConnection])
  const loadMatch = useCallback((id: string) => readConnection(() => client.match(id)), [client, readConnection])
  const loadContact = useCallback((id: string) => readConnection(() => client.contact(id)), [client, readConnection])
  const loadPlanResponses = useCallback((id: string, cursor?: string) => readConnection(() => client.planResponses(id, cursor)), [client, readConnection])
  const loadActivity = useCallback((scope: 'active' | 'archive', includeHidden: boolean, cursor?: string, planId?: string, view?: 'all' | 'own') => readConnection(() => client.activity(scope, includeHidden, cursor, planId, view)), [client, readConnection])
  const loadDialogs = useCallback((cursor?: string) => readConnection(() => client.dialogs(cursor)), [client, readConnection])
  const hideArchive = useCallback((planId: string, hidden: boolean) => readConnection(() => client.archiveVisibility(planId, hidden)), [client, readConnection])
  const loadChat = useCallback((id: string) => readConnection(() => client.chat(id)), [client, readConnection])
  const loadMessages = useCallback((id: string, direction?: { before?: number; after?: number }) => readConnection(() => client.messages(id, direction)), [client, readConnection])
  const sendMessage = useCallback(async (id: string, text: string, key: string) => { const result = await readConnection(() => client.sendMessage(id, text, key)); void navigationChanged(); return result }, [client, readConnection, navigationChanged])
  const readChat = useCallback(async (id: string, sequence: number) => { const result = await readConnection(() => client.readChat(id, sequence)); void navigationChanged(); return result }, [client, readConnection, navigationChanged])
  async function writeConnection(operation: () => Promise<PlanResponse>): Promise<PlanResponse | null> {
    if (!verifiedUser || client.userId !== verifiedUser || busy || writeFlight.current || closing.current) return null
    const epoch = authEpoch.current
    writeFlight.current = true; setBusy(true); setConnectionsError('')
    try {
      const result = await operation()
      if (!active.current || closing.current || epoch !== authEpoch.current) return null
      if (refreshFlight.current?.epoch === epoch) await refreshFlight.current.task
      if (connectionFlight.current?.epoch === epoch) await connectionFlight.current.task
      await Promise.all([refreshPlans(epoch), refreshConnections(epoch)])
      if (active.current && epoch === authEpoch.current) { setActivityRevision(value => value + 1); void navigationChanged() }
      return active.current && !closing.current && epoch === authEpoch.current ? result : null
    } catch (error) {
      if (active.current && !closing.current && epoch === authEpoch.current) {
        const message = error instanceof Error ? error.message : 'Не удалось сохранить отклик'
        report(error)
        if (error instanceof ApiError && error.status === 409) await Promise.all([refreshPlans(epoch), refreshConnections(epoch)])
        if (active.current && epoch === authEpoch.current) setConnectionsError(message)
      }
      return null
    } finally { writeFlight.current = false; if (active.current) setBusy(false) }
  }

  async function writePlan(operation: () => Promise<PublishedPlan>, message: string): Promise<boolean> {
    if (writeFlight.current) return false
    if (!verifiedUser || client.userId !== verifiedUser || busy || closing.current) {
      setPlanError('Сначала войди через Telegram и сохрани анкету'); return false
    }
    const epoch = authEpoch.current
    writeFlight.current = true; setBusy(true); setPlanError('')
    try {
      const saved = await operation()
      if (!active.current || closing.current || epoch !== authEpoch.current) return false
      setData(current => ({ ...current, ownPlans: [saved, ...current.ownPlans.filter(plan => plan.id !== saved.id)] }))
      setDailyQuota(unavailableQuota())
      if (refreshFlight.current?.epoch === epoch) await refreshFlight.current.task
      await refreshPlans(epoch)
      if (epoch !== authEpoch.current || closing.current || !active.current) return false
      setActivityRevision(value => value + 1); void navigationChanged()
      notify(message); return true
    } catch (error) {
      if (epoch === authEpoch.current && active.current && !closing.current) {
        setPlanError(error instanceof Error ? error.message : 'Не удалось сохранить план')
        report(error)
        if (refreshFlight.current?.epoch === epoch) await refreshFlight.current.task
        await refreshPlans(epoch)
      }
      return false
    } finally { writeFlight.current = false; if (active.current) setBusy(false) }
  }

  return <AppContext.Provider value={{ erasure, places, verification,
    editorial,
    safety, meeting, admin, trackPlanView,
    navigationSummary: authorization.status === 'verified' ? navigationSummary : null, refreshNavigation, activityRevision, loadDialogs,
    data, plans: data.ownPlans, loadCatalogue,
    authorization, busy, dailyQuota, plansLoading, plansError, planError,
    incomingResponses, outgoingResponses, connectionsLoading, connectionsError, refreshConnections,
    loadPlan, loadAuthor, loadCapacity, loadMatch, loadContact,
    loadPlanResponses,
    loadActivity, hideArchive, loadChat, loadMessages, sendMessage, readChat,
    respond: (plan, key) => writeConnection(() => client.sendResponse(plan, key)),
    decide: (response, decision) => writeConnection(() => client.decideResponse(response, decision)),
    refreshPlans,
    toast, notify, async retryAuthorization() { autoAuthDisabled.current = false; await authenticate(true) },
    profileError,
    async saveProfile(profile: Profile, file?: File | null) {
      if (writeFlight.current) return false
      if (authorization.status !== 'verified' || busy || closing.current) { notify('Сначала войди через Telegram'); return false }
      writeFlight.current = true; setBusy(true); setProfileError('')
      const epoch = authEpoch.current
      try {
        const saved = await client.saveProfile(profile, file)
        if (!active.current || closing.current || epoch !== authEpoch.current) return false
        setData(current => ({ ...current, profile: saved })); notify('Анкета сохранена')
        return true
      } catch (error) { if (epoch === authEpoch.current) { setProfileError(error instanceof Error ? error.message : 'Не удалось сохранить анкету'); report(error) }; return false }
      finally { writeFlight.current = false; if (active.current) setBusy(false) }
    },
    async deleteAccount() {
      if (busy || closing.current) return false
      const epoch = authEpoch.current
      const expectedUserId = authorization.status === 'verified' ? authorization.userId : null
      closing.current = true; setBusy(true)
      try {
        await client.idle()
        if (!expectedUserId || epoch !== authEpoch.current || client.userId !== expectedUserId) {
          notify('Аккаунт сменился. Открой анкету заново'); return false
        }
        const result = await client.deleteAccount(expectedUserId)
        if (!active.current) return false
        setData(emptyState()); setDailyQuota(unavailableQuota()); setAuthorization({ status: 'unverified' })
        setIncomingResponses([]); setOutgoingResponses([]); setConnectionsError('')
        autoAuthDisabled.current = true
        clearLegacyData(true)
        notify(result.media_cleanup_pending ? 'Аккаунт удалён. Очистка файлов будет повторена сервером' : 'Аккаунт и фотографии удалены')
        return true
      } catch (error) { closing.current = false; report(error); return false }
      finally { closing.current = false; if (active.current) setBusy(false) }
    },
    createPlan: (plan, key) => writePlan(() => client.createPlan(plan, key), 'План сохранён на сервере'),
    editPlan: (plan, fields) => writePlan(() => client.editPlan(plan, fields), 'Изменения сохранены'),
    publishPlan: plan => writePlan(() => client.planCommand(plan, 'publish'), 'План опубликован'),
    cancelPlan: plan => writePlan(() => client.planCommand(plan, 'cancel'), 'План отменён'),
    reset() {
      clearLegacyData(true)
      notify('Данные на устройстве очищены. Серверные анкета и планы сохранены')
    },
  }}>{children}</AppContext.Provider>
}

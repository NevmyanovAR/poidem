import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Camera, X } from 'lucide-react'
import { useAppData } from '../state/context'
import { entryPromptDue, PhotoPromptContext, recordPhotoPrompt, type PhotoPromptKind } from '../state/photoVerificationPrompt'
import '../verification-prompts.css'

interface Prompt { identity: string; photo: string; kind: PhotoPromptKind; route: string; trigger?: HTMLElement; resolve?: (proceed: boolean) => void }
const safeEntryRoutes = new Set(['/home', '/catalog', '/plans', '/inspiration', '/chats'])
const safeSurface = () => !document.querySelector('dialog[open], [data-capturing="true"]') && !document.activeElement?.matches('input, textarea, select, [contenteditable="true"]')

export function PhotoVerificationPrompts({ children }: { children: ReactNode }) {
  const { authorization, data, verification, admin } = useAppData()
  const identity = authorization.status === 'verified' ? authorization.userId : ''
  const photo = data.profile?.photoId ?? ''
  const location = useLocation(), navigate = useNavigate()
  const route = location.pathname + location.search
  const [prompt, setPrompt] = useState<Prompt | null>(null)
  const active = useRef<Prompt | null>(null), actionFlight = useRef(false)
  const entry = useRef({ identity: '', attempted: false })
  const current = useRef({ identity, photo, route })
  useLayoutEffect(() => { current.current = { identity, photo, route } }, [identity, photo, route])
  const dismiss = useCallback((proceed = false) => {
    const previous = active.current
    active.current = null; setPrompt(null)
    previous?.resolve?.(proceed && !!previous.trigger?.isConnected && previous.identity === current.current.identity && previous.photo === current.current.photo && previous.route === current.current.route)
  }, [])
  useEffect(() => {
    if (active.current && (active.current.identity !== identity || active.current.photo !== photo || active.current.route !== route)) dismiss()
    // Retrying the same account's authentication is not a new app entry.
    if (identity && entry.current.identity !== identity) entry.current = { identity, attempted: false }
  }, [identity, photo, route, dismiss])
  useEffect(() => () => { active.current?.resolve?.(false); active.current = null }, [])

  const eligible = useCallback(async (expected: typeof current.current) => {
    if (!expected.identity || !expected.photo) return false
    try {
      const [status, moderation] = await Promise.all([verification.verificationStatus(), admin.ownModeration()])
      return current.current.identity === expected.identity && current.current.photo === expected.photo && current.current.route === expected.route
        && status.photo_id === expected.photo && status.available && !status.photo_verified && status.state !== 'pending'
        && status.request?.state !== 'pending' && !moderation.restricted
        && !moderation.items.some(row => row.active && row.action === 'require_photo')
    } catch { return false /* An optional invitation never replaces the original API's error handling. */ }
  }, [verification, admin])

  useEffect(() => {
    if (!identity || !photo || entry.current.attempted || !safeEntryRoutes.has(location.pathname)) return
    // Evaluate the entry once, not when twelve hours expire during ordinary work.
    if (!entryPromptDue(identity) || actionFlight.current || active.current || !safeSurface()) { entry.current.attempted = true; return }
    let live = true
    const expected = { identity, photo, route }
    void eligible(expected).then(allowed => {
      if (!live) return
      entry.current.attempted = true
      if (!allowed || !entryPromptDue(identity) || actionFlight.current || active.current || !safeSurface()) return
      const next: Prompt = { ...expected, kind: 'entry' }
      active.current = next; setPrompt(next)
    })
    return () => { live = false }
  }, [identity, photo, route, location.pathname, eligible])

  const ask = useCallback(async (kind: 'publish' | 'respond', trigger: HTMLElement) => {
    if (actionFlight.current) return false
    actionFlight.current = true
    const expected = current.current
    try {
      if (active.current && active.current.kind !== 'entry') return false
      const allowed = await eligible(expected)
      // Leaving and returning can restore the same URL, account and photo.
      // Only the original, still mounted action may continue without a prompt.
      if (current.current !== expected || !trigger.isConnected) return false
      if (!allowed) return true
      if (!active.current && !safeSurface()) return false
      return await new Promise<boolean>(resolve => {
        const next: Prompt = { ...expected, kind, trigger, resolve }
        active.current = next; setPrompt(next)
      })
    } finally { actionFlight.current = false }
  }, [eligible])

  // Revalidate an open dialog on the existing foreground event (no cached badge).
  useEffect(() => {
    const refresh = () => {
      const expected = active.current
      if (expected) void eligible(expected).then(allowed => { if (!allowed && active.current === expected) dismiss() })
    }
    window.addEventListener('poidem:foreground-refresh', refresh)
    return () => window.removeEventListener('poidem:foreground-refresh', refresh)
  }, [eligible, dismiss])

  return <PhotoPromptContext.Provider value={ask}>{children}{prompt && prompt.identity === identity && prompt.photo === photo && prompt.route === route && <PhotoPromptDialog
    key={`${prompt.identity}:${prompt.photo}`} kind={prompt.kind} identity={identity} trigger={prompt.trigger}
    onFinish={choice => {
      const origin = prompt.route
      dismiss(choice === 'continue')
      if (choice === 'verify') navigate('/settings/photo-verification', { state: { verificationReturn: origin } })
    }}
  />}</PhotoPromptContext.Provider>
}

function PhotoPromptDialog({ kind, identity, trigger, onFinish }: { kind: PhotoPromptKind; identity: string; trigger?: HTMLElement; onFinish: (choice: 'close' | 'continue' | 'verify') => void }) {
  const ref = useRef<HTMLDialogElement>(null), finish = useRef(onFinish)
  const historyToken = useRef(''), lifecycle = useRef(0)
  useLayoutEffect(() => { finish.current = onFinish }, [onFinish])
  const close = useRef<(choice: 'close' | 'continue' | 'verify') => void>(() => {})
  useLayoutEffect(() => {
    const generation = ++lifecycle.current
    // Safari does not focus a button on pointer click. Remember the actual
    // action trigger explicitly instead of assuming activeElement is that button.
    const dialog = ref.current!, previous = trigger ?? document.activeElement
    const overflow = document.documentElement.style.overflow
    document.documentElement.style.overflow = 'hidden'
    let tracked = false, closing = false, choice: 'close' | 'continue' | 'verify' = 'close'
    const token = historyToken.current ||= crypto.randomUUID()
    try {
      // Reuse the same entry during StrictMode's setup/cleanup probe.
      if (window.history.state?.poidemVerificationPrompt !== token) window.history.pushState({ ...window.history.state, poidemVerificationPrompt: token }, '')
      tracked = true
    } catch { /* Escape/close remain available. */ }
    const pop = (event: PopStateEvent) => {
      event.stopImmediatePropagation(); tracked = false
      finish.current(choice)
    }
    const back = (event: Event) => { event.preventDefault(); close.current('close') }
    close.current = next => {
      if (closing) return
      closing = true; choice = next
      if (tracked) window.history.back()
      else finish.current(choice)
    }
    window.addEventListener('popstate', pop, true)
    window.addEventListener('poidem:overlay-back', back)
    dialog.showModal()
    if (entryPromptDue(identity)) recordPhotoPrompt(identity)
    window.dispatchEvent(new Event('poidem:verification-dialog'))
    const releaseHistory = () => {
      if (lifecycle.current !== generation || !tracked || window.history.state?.poidemVerificationPrompt !== token) return
      // Server invalidation removes its history entry too; Router must stay
      // on the underlying screen. The next StrictMode setup cancels this.
      window.addEventListener('popstate', event => event.stopImmediatePropagation(), { capture: true, once: true })
      window.history.back()
    }
    return () => {
      dialog.close()
      window.removeEventListener('popstate', pop, true)
      window.removeEventListener('poidem:overlay-back', back)
      queueMicrotask(releaseHistory)
      document.documentElement.style.overflow = overflow
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true })
      window.dispatchEvent(new Event('poidem:verification-dialog'))
    }
  }, [identity, trigger])
  return <dialog ref={ref} className={`photo-prompt photo-prompt-${kind === 'entry' ? 'entry' : 'action'}`} aria-labelledby="photo-prompt-title" aria-describedby="photo-prompt-description"
    onCancel={event => { event.preventDefault(); close.current('close') }} onClick={event => { if (event.target === event.currentTarget) close.current('close') }}>
    <div className="photo-prompt-card">
      <button className="photo-prompt-close" aria-label="Закрыть приглашение" type="button" onClick={() => close.current('close')}><X size={22} /></button>
      <Camera className="photo-prompt-camera" size={36} aria-hidden="true" />
      <h2 id="photo-prompt-title">Подтверди своё фото</h2>
      <p id="photo-prompt-description">Проверочный снимок не публикуется. Документы не нужны.</p>
      <div className="photo-prompt-actions"><button className="button photo-prompt-primary" type="button" onClick={() => close.current('verify')}>Подтвердить фото</button>
        <button className="button photo-prompt-secondary" type="button" onClick={() => close.current(kind === 'entry' ? 'close' : 'continue')}>{kind === 'entry' ? 'Позже' : kind === 'publish' ? 'Опубликовать без проверки' : 'Отправить отклик без проверки'}</button></div>
    </div>
  </dialog>
}

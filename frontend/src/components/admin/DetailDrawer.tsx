import { useContext, useId, useLayoutEffect, useRef, type ReactNode } from 'react'
import { EmbeddedDetails } from './taskPanel'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { X } from 'lucide-react'

interface Props {
  title: string
  status?: ReactNode
  selectionKey: string
  closeLabel?: string
  busy?: boolean
  returnFocus?: HTMLElement | null
  onClose: () => void
  children: ReactNode
  actions?: ReactNode
  className?: string
}

// Presentation only: preserve the mounted list, its form values and both scroll axes.
export function DetailDrawer(props: Props) {
  const embedded = useContext(EmbeddedDetails)
  const body = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => { if (body.current) body.current.scrollTop = 0 }, [props.selectionKey])
  if (embedded) return <div className="moderation-embedded-detail"><div className="moderation-embedded-body" ref={body}>{props.status && <p className="small-note" role="status">{props.status}</p>}{props.children}</div>{props.actions && <footer className="admin-drawer-actions">{props.actions}</footer>}</div>
  return <StandaloneDrawer {...props} />
}

function StandaloneDrawer({ title, status, selectionKey, closeLabel = 'Закрыть подробности', busy = false, returnFocus, onClose, children, actions, className = '' }: Props) {
  const dialog = useRef<HTMLDialogElement>(null), heading = useRef<HTMLHeadingElement>(null), content = useRef<HTMLDivElement>(null)
  const callbacks = useRef({ onClose, busy }), close = useRef(() => {})
  const titleId = useId()
  const navigate = useNavigate()
  useLayoutEffect(() => { callbacks.current = { onClose, busy } }, [onClose, busy])
  useLayoutEffect(() => {
    const node = dialog.current!, body = document.body, root = document.documentElement
    const trigger = returnFocus ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null)
    const x = window.scrollX, y = window.scrollY, route = window.location.pathname + window.location.search
    const saved = { position: body.style.position, top: body.style.top, width: body.style.width, overflow: root.style.overflow }
    const token = crypto.randomUUID()
    let live = true, tracked = false, closing = false
    let restoration: ScrollRestoration | null = null, frame = 0
    const preserveScroll = () => {
      // Native history restoration runs after popstate and would overwrite our return scroll.
      restoration ??= window.history.scrollRestoration
      window.history.scrollRestoration = 'manual'; cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        window.history.scrollRestoration = restoration!; restoration = null
        if (!node.open && sameRoute()) window.scrollTo({ left: x, top: y, behavior: 'instant' })
      })
    }
    body.style.width = `${root.clientWidth}px`; body.style.position = 'fixed'; body.style.top = `${-y}px`; root.style.overflow = 'hidden'
    const sameRoute = () => route === window.location.pathname + window.location.search
    const reserve = () => { try { window.history.pushState({ ...window.history.state, poidemAdminDrawer: token }, ''); tracked = true } catch { tracked = false } }
    // StrictMode's throwaway effect must not create an extra browser history entry.
    queueMicrotask(() => { if (live) reserve() })
    const otherDialog = () => document.querySelector<HTMLDialogElement>('dialog.modal[open], dialog.photo-lightbox[open]')
    const dismissTop = () => { const top = otherDialog(); if (!top) return false; top.dispatchEvent(new Event('cancel', { cancelable: true })); return true }
    close.current = () => {
      if (callbacks.current.busy || closing) return
      closing = true
      if (tracked && sameRoute() && window.history.state?.poidemAdminDrawer === token) window.history.back()
      else { tracked = false; callbacks.current.onClose() }
    }
    const pop = (event: PopStateEvent) => {
      if (!sameRoute()) { tracked = false; callbacks.current.onClose(); return }
      preserveScroll()
      event.stopImmediatePropagation()
      if (callbacks.current.busy || otherDialog()) { reserve(); dismissTop(); return }
      tracked = false; callbacks.current.onClose()
    }
    const back = (event: Event) => {
      if (event.defaultPrevented) return
      event.preventDefault()
      if (!dismissTop()) close.current()
    }
    const viewport = window.visualViewport
    const resize = () => {
      node.style.setProperty('--admin-drawer-height', `${viewport?.height ?? window.innerHeight}px`)
      node.style.setProperty('--admin-drawer-top', `${viewport?.offsetTop ?? 0}px`)
    }
    resize(); node.showModal(); heading.current?.focus({ preventScroll: true })
    window.addEventListener('popstate', pop, true)
    window.addEventListener('poidem:overlay-back', back)
    viewport?.addEventListener('resize', resize); viewport?.addEventListener('scroll', resize)
    window.addEventListener('resize', resize)
    return () => {
      live = false; node.close()
      window.removeEventListener('popstate', pop, true); window.removeEventListener('poidem:overlay-back', back)
      viewport?.removeEventListener('resize', resize); viewport?.removeEventListener('scroll', resize); window.removeEventListener('resize', resize)
      // Saving or a permission change can unmount the panel without its close button.
      if (tracked && sameRoute() && window.history.state?.poidemAdminDrawer === token) {
        const consume = (event: PopStateEvent) => { if (sameRoute()) { preserveScroll(); event.stopImmediatePropagation() } }
        window.addEventListener('popstate', consume, { capture: true, once: true }); window.history.back()
      }
      body.style.position = saved.position; body.style.top = saved.top; body.style.width = saved.width; root.style.overflow = saved.overflow
      window.scrollTo({ left: x, top: y, behavior: 'instant' })
      if (trigger?.isConnected) trigger.focus({ preventScroll: true })
      // WebKit can restore a nested dialog's old focus after React's layout cleanup.
      requestAnimationFrame(() => {
        if (sameRoute() && trigger?.isConnected && !document.querySelector('dialog[open]')) trigger.focus({ preventScroll: true })
      })
    }
    // The lifetime belongs to the open panel, not each fetched record or render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useLayoutEffect(() => { if (content.current) content.current.scrollTop = 0; heading.current?.focus({ preventScroll: true }) }, [selectionKey])
  return createPortal(<dialog ref={dialog} className={`admin-workspace admin-drawer ${className}`} aria-labelledby={titleId} aria-busy={busy} onKeyDown={event => {
    if (event.target instanceof Element && event.target.closest('dialog') !== event.currentTarget) return
    if (event.key !== 'Tab') return
    const targets = [...event.currentTarget.querySelectorAll<HTMLElement>('a[href], button, input, textarea, select, [tabindex]')].filter(node => node.tabIndex >= 0 && !node.matches(':disabled') && node.getClientRects().length > 0)
    event.preventDefault()
    if (!targets.length) { heading.current?.focus({ preventScroll: true }); return }
    const index = targets.indexOf(document.activeElement as HTMLElement)
    const next = index < 0 ? event.shiftKey ? targets.length - 1 : 0 : (index + (event.shiftKey ? -1 : 1) + targets.length) % targets.length
    targets[next].focus()
  }} onClickCapture={event => {
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null
    if (!(link instanceof HTMLAnchorElement) || link.origin !== window.location.origin || link.pathname !== '/admin' || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.defaultPrevented) return
    // The reserved overlay entry becomes the destination; Back still returns to the list.
    event.preventDefault(); navigate(link.pathname + link.search + link.hash, { replace: true })
  }} onCancel={event => { if (event.target !== event.currentTarget) return; event.preventDefault(); event.stopPropagation(); close.current() }} onClick={event => { if (event.target === event.currentTarget && event.clientX < event.currentTarget.getBoundingClientRect().left) close.current() }}>
    <header className="admin-drawer-heading"><div><h2 id={titleId} ref={heading} tabIndex={-1}>{title}</h2>{status && <div className="admin-drawer-status">{status}</div>}</div><button type="button" className="admin-drawer-close" aria-label={closeLabel} disabled={busy} onClick={() => close.current()}><X size={22} aria-hidden="true" /></button></header>
    <div className="admin-drawer-scroll" ref={content}>{children}</div>
    {actions && <footer className="admin-drawer-actions">{actions}</footer>}
  </dialog>, document.body)
}

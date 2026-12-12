import { createContext, useContext } from 'react'

export type PhotoPromptKind = 'entry' | 'publish' | 'respond'
export const PhotoPromptContext = createContext<(kind: Exclude<PhotoPromptKind, 'entry'>, trigger: HTMLElement) => Promise<boolean>>(async () => true)
export const usePhotoVerificationPrompt = () => useContext(PhotoPromptContext)

// Only a presentation timestamp, never authentication or verification status.
const shown = new Map<string, number>()
export const PHOTO_PROMPT_INTERVAL = 12 * 60 * 60 * 1000
const key = (identity: string) => `poidem:verification-invitation:v2:${identity}`
export function entryPromptDue(identity: string) {
  let timestamp = shown.get(identity) ?? 0
  try { timestamp = Math.max(timestamp, Number(localStorage.getItem(key(identity))) || 0) } catch { /* Session memory remains effective. */ }
  return !timestamp || timestamp > Date.now() || Date.now() - timestamp >= PHOTO_PROMPT_INTERVAL
}
export function recordPhotoPrompt(identity: string) {
  const timestamp = Date.now()
  shown.set(identity, timestamp)
  try { localStorage.setItem(key(identity), String(timestamp)) } catch { /* No sensitive data or persistent status. */ }
}

export function verificationReturn(state: unknown) {
  const target = state && typeof state === 'object' && 'verificationReturn' in state ? state.verificationReturn : null
  return typeof target === 'string' && (/^\/people\/[0-9a-f-]{36}$/.test(target) || /^\/plans(?:\?tab=(?:own|outgoing|incoming|archive)(?:&plan=[0-9a-f-]{36})?)?$/.test(target) || ['/home', '/catalog', '/inspiration', '/chats', '/profile'].includes(target)) ? target : '/settings'
}

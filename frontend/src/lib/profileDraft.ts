import type { Profile } from '../types'

// A convenience draft, never a source of identity or saved profile data.
// Only read after the backend has confirmed this UUID; no photos/credentials.
const prefix = 'poidem:profile-draft:v1:'
const lifetime = 24 * 60 * 60 * 1000
type Fields = Pick<Profile, 'name' | 'age' | 'gender' | 'preference' | 'bio' | 'interests'>
export type ProfileDraft = { fields: Fields; step: number; needsPhoto: boolean; version: number; savedAt: number }
const key = (id: string) => `${prefix}${id}`

export function readProfileDraft(id: string, version: number): ProfileDraft | null {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key(id)) ?? 'null')
    if (!raw || typeof raw !== 'object') return null
    const d = raw as ProfileDraft, f = d.fields
    if (!f || !Number.isFinite(d.savedAt) || Date.now() - d.savedAt > lifetime || d.savedAt > Date.now() || d.version !== version ||
      ![1, 2].includes(d.step) || typeof d.needsPhoto !== 'boolean' ||
      typeof f.name !== 'string' || f.name.length > 40 || typeof f.age !== 'string' || f.age.length > 30 ||
      !['', 'woman', 'man', 'other'].includes(f.gender) || !['', 'women', 'men', 'any'].includes(f.preference) ||
      typeof f.bio !== 'string' || f.bio.length > 300 || !Array.isArray(f.interests) || f.interests.length > 3 ||
      !f.interests.every(i => typeof i === 'string' && i.length < 100)) {
      localStorage.removeItem(key(id)); return null
    }
    // Explicit allowlist even if storage was edited externally.
    return { fields: { name: f.name, age: f.age, gender: f.gender, preference: f.preference, bio: f.bio, interests: [...f.interests] }, step: d.step, needsPhoto: d.needsPhoto, version, savedAt: d.savedAt }
  } catch { return null }
}
export function writeProfileDraft(id: string, profile: Profile, step: number, needsPhoto: boolean): boolean {
  try {
    const { name, age, gender, preference, bio, interests } = profile
    localStorage.setItem(key(id), JSON.stringify({ fields: { name, age, gender, preference, bio, interests }, step, needsPhoto, version: profile.serverVersion ?? 0, savedAt: Date.now() }))
    return true
  } catch { return false }
}
export function clearProfileDraft(id: string) {
  try { localStorage.removeItem(key(id)) } catch { /* Storage may be unavailable. */ }
}

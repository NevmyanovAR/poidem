import type { TaskKind } from '../../src/api/moderation'

// Small synthetic fixture for existing workflow tests; global paging has separate coverage.
export function moderationPage(kind: TaskKind, values: { id: string; title: string; state: string }[]) {
  return { items: values.map(row => ({ ...row, kind, created_at: '2026-12-01T10:00:00Z', waiting_minutes: 20, urgent: false, actionable: true })), counts: { reports: 0, photos: 0, places: 0, reviews: 0, erasures: 0, [kind]: values.length }, total: values.length, next_cursor: null, server_time: '2026-12-01T10:00:00Z' }
}

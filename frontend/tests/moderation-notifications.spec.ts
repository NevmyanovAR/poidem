import { expect, test } from '@playwright/test'
import { moderationPage } from './helpers/moderationQueue'
import { author, launch, scenario } from './connectionScenario'

test('staff subscription is explicit, survives reload and handles a failed update', async ({ page }) => {
  await scenario().install(page, author)
  const state = { enabled: false, version: 3, writes: 0, fail: true }
  await page.route('**/api/v1/admin/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/v1/admin/moderation/queue') return route.fulfill({ json: moderationPage('reports', []) })
    if (path.endsWith('/session')) return route.fulfill({ json: { role: 'moderator', permissions: ['moderation'] } })
    if (path.endsWith('/notification-settings')) {
      if (route.request().method() === 'PUT') {
        state.writes++
        expect(route.request().headers()['x-csrf-token']).toBe('synthetic-only')
        if (state.fail) return route.fulfill({ status: 503, json: { error: { code: 'UNAVAILABLE', message: 'Не удалось сохранить настройку' } } })
        const body = route.request().postDataJSON()
        expect(body.expected_version).toBe(state.version)
        state.enabled = body.enabled; state.version++
      }
      return route.fulfill({ json: { ...state, bot_ready: false, bot_notifications_enabled: false } })
    }
    return route.fulfill({ json: { items: [], next_cursor: null } })
  })
  await launch(page, '/admin?section=moderation')
  await page.getByText('Уведомления модерации', { exact: true }).click()
  const checkbox = page.getByRole('checkbox', { name: 'Получать уведомления модерации в Telegram' })
  await expect(checkbox).not.toBeChecked()
  await checkbox.click()
  await expect(page.getByRole('alert')).toContainText('Не удалось сохранить настройку')
  await expect(checkbox).not.toBeChecked()
  state.fail = false
  await checkbox.click()
  await expect(checkbox).toBeChecked()
  await expect(page.getByText('Открой бота, нажми «Старт» и включи уведомления в его настройках')).toBeVisible()
  await page.reload()
  await page.getByText('Уведомления модерации', { exact: true }).click()
  await expect(checkbox).toBeChecked()
  for (const width of [320,360,390,430,1366,1920]) {
    await page.setViewportSize({ width, height: 900 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1)
  }
  await checkbox.click()
  await expect(checkbox).not.toBeChecked()
  expect(state.writes).toBe(3)
})

test('ordinary user cannot see administrative notification settings', async ({ page }) => {
  await scenario().install(page, author)
  await page.route('**/api/v1/admin/session', route => route.fulfill({ status: 403, json: { error: { code: 'ADMIN_REQUIRED', message: 'Доступ ограничен' } } }))
  await launch(page, '/admin')
  await expect(page.getByRole('heading', { name: 'Доступ ограничен' })).toBeVisible()
  await expect(page.getByText('Уведомления модерации', { exact: true })).toHaveCount(0)
})

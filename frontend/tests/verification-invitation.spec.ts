import { expect, test, type Page } from '@playwright/test'
import { author, responder, scenario, launch } from './connectionScenario'
import type { VerificationState, VerificationRequest } from '../src/api/verification'
import type { ModerationCase } from '../src/api/moderationActions'

const request = (): VerificationRequest => ({ id: author, state: 'pending', version: 1, created_at: new Date().toISOString(), submitted_at: new Date().toISOString(), expires_at: '2099-01-01T10:00:00Z', reviewed_at: null, instruction: 'Покажи открытую ладонь рядом с лицом', reason: null, reason_code: null, consent_version: 'synthetic-only' })
async function setup(page: Page, identity = author) {
  await scenario().install(page, identity)
  const data = { value: { photo_id: identity, available: true, state: 'unverified', photo_verified: false, consent_version: 'synthetic-only', consent_text: 'Синтетическое согласие браузерного теста', request: null, retention: { pending_hours: 72, reviewed_hours: 0 } } as VerificationState, rows: [] as ModerationCase[] }
  await page.route('**/api/v1/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/v1/me/photo-verification') return route.fulfill({ json: data.value })
    if (path === '/api/v1/me/moderation') return route.fulfill({ json: { restricted: data.rows.length > 0, items: data.rows } })
    return route.fallback()
  })
  return data
}
async function openPhoto(page: Page) { await launch(page, '/profile'); await page.getByRole('button', { name: 'Продолжить', exact: true }).click() }
const invitation = (page: Page) => page.getByRole('complementary', { name: 'Подтверждение фотографии', exact: true })

test('dismissal lasts across polling, tabs and login, and is isolated by verified account', async ({ page }, info) => {
  await setup(page)
  await openPhoto(page)
  await expect(invitation(page)).toContainText('Подтверди своё фото')
  for (const width of [320, 360, 375]) {
    await page.setViewportSize({ width, height: 740 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    await expect(page.getByRole('link', { name: 'Создать свой план', exact: true })).toHaveCount(0)
  }
  await page.screenshot({ path: info.outputPath('photo-invitation-375.png'), fullPage: true })
  await invitation(page).getByRole('button', { name: 'Скрыть приглашение на три дня' }).click()
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(invitation(page)).toHaveCount(0)
  await launch(page, '/catalog'); await openPhoto(page)
  await expect(invitation(page)).toHaveCount(0)
  await page.goto('about:blank'); await page.unrouteAll({ behavior: 'wait' })
  await setup(page, responder); await openPhoto(page)
  await expect(invitation(page)).toBeVisible()
  await page.goto('about:blank'); await page.unrouteAll({ behavior: 'wait' })
  await setup(page, author); await openPhoto(page)
  await expect(invitation(page)).toHaveCount(0)
  const value = await page.evaluate(identity => localStorage.getItem(`poidem:verification-invitation:v1:${identity}`), author)
  expect(value).toMatch(/^\d+$/)
})

test('invitation returns after three days and approval always removes it', async ({ page }) => {
  await page.clock.install()
  const data = await setup(page)
  await openPhoto(page)
  await invitation(page).getByRole('button', { name: 'Скрыть приглашение на три дня' }).click()
  await page.clock.fastForward(3 * 86400000 + 1)
  await expect(invitation(page)).toBeVisible()
  data.value = { ...data.value, state: 'verified', photo_verified: true }
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(invitation(page)).toHaveCount(0)
})

test('pending, rejection, expiry and changed-photo states use server status, not dismissal storage', async ({ page }) => {
  const data = await setup(page)
  data.value = { ...data.value, state: 'pending', request: request(), available: false }
  await openPhoto(page)
  await expect(invitation(page)).toContainText('Фото на проверке')
  await invitation(page).getByRole('link', { name: 'Посмотреть статус' }).click()
  await expect(page.getByRole('button', { name: 'Отозвать согласие и удалить снимки' })).toBeVisible()
  data.value = { ...data.value, available: true, state: 'rejected', request: { ...request(), state: 'rejected', reason: 'Лицо плохо видно' } }
  await openPhoto(page)
  await expect(invitation(page)).toContainText('Лицо плохо видно')
  await expect(invitation(page).getByRole('link', { name: 'Попробовать ещё раз' })).toBeVisible()
  data.value = { ...data.value, state: 'unverified', request: { ...request(), state: 'expired', reason_code: 'timeout' } }
  await launch(page, '/settings/photo-verification')
  await expect(page.getByText('Срок заявки истёк.', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Открыть камеру' })).toBeDisabled()
  data.value = { ...data.value, state: 'invalidated', request: { ...request(), state: 'expired', reason_code: 'photo_changed' } }
  await launch(page, '/settings/photo-verification')
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(page.getByText('Проверка недействительна после смены фотографии')).toBeVisible()
  await expect(page.getByText('Лицо плохо видно')).toHaveCount(0)
})

test('required correction stays visible when collection or camera is unavailable, with a review path', async ({ page }, info) => {
  const data = await setup(page)
  data.rows = [{ id: author, case_id: author, action: 'require_photo', label: 'Нужно заменить и подтвердить фото', reason: 'Основное фото нужно заменить', created_at: new Date().toISOString(), expires_at: null, version: 2, case_version: 2, active: true, lifted: false, progress: 'Нужно заменить фото', next_actor: 'Ты', review_requested: false, plan_id: null, history: [] }]
  data.value.available = false
  for (const width of [320, 360, 375]) {
    await page.setViewportSize({ width, height: 740 })
    await openPhoto(page)
    await expect(invitation(page)).toHaveCount(0)
    await launch(page, '/home')
    await expect(page.getByRole('link', { name: /Замени фотографию/ })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Скрыть приглашение на три дня' })).toHaveCount(0)
    await launch(page, '/settings/photo-verification')
    await expect(page.getByRole('link', { name: 'Причины и повторный разбор', exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    if (width === 375) await page.screenshot({ path: info.outputPath('photo-correction-375.png'), fullPage: true })
  }
  data.value.available = true
  await page.addInitScript(() => Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined }))
  await launch(page, '/settings/photo-verification')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Открыть камеру' }).click()
  await expect(page.getByRole('alert')).toContainText('Камера недоступна')
  await page.getByRole('link', { name: 'Причины ограничения и повторный разбор', exact: true }).click()
  await page.getByText('Не получается исправить или не согласен?', { exact: true }).click()
  await expect(page.getByRole('button', { name: 'Запросить повторный разбор', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Запросить повторный разбор', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Запросить повторный разбор', exact: true })
  await page.setViewportSize({ width: 375, height: 460 })
  await modal.getByLabel('Что нужно пересмотреть').fill('Камера временно недоступна, прошу повторно рассмотреть требование')
  await expect(modal.getByRole('button', { name: 'Отправить на рассмотрение' })).toBeVisible()
  await modal.getByRole('button', { name: 'Отправить на рассмотрение' }).scrollIntoViewIfNeeded()
  await expect(modal.getByRole('button', { name: 'Отправить на рассмотрение' })).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
})

test('blocked browser storage keeps dismissal in memory without breaking status reads', async ({ page }) => {
  await page.addInitScript(() => {
    Storage.prototype.getItem = () => { throw new DOMException('blocked', 'SecurityError') }
    Storage.prototype.setItem = () => { throw new DOMException('blocked', 'SecurityError') }
  })
  await setup(page)
  await openPhoto(page)
  await invitation(page).getByRole('button', { name: 'Скрыть приглашение на три дня' }).click()
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(invitation(page)).toHaveCount(0)
})

test('unverified browser and disabled collection never show an invitation; settings remain accessible', async ({ page }) => {
  const data = await setup(page)
  data.value.available = false
  await openPhoto(page)
  await expect(invitation(page)).toHaveCount(0)
  await launch(page, '/settings')
  await page.getByRole('link', { name: /Подтверждение фото/ }).click()
  await expect(page.getByText('Подтверждение фото пока недоступно', { exact: true })).toBeVisible()
  await page.goto('/home')
  await expect(invitation(page)).toHaveCount(0)
})

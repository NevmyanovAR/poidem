import { expect, test, type Page } from '@playwright/test'
import { author, responder, planId, scenario, launch } from './connectionScenario'
import type { VerificationState, VerificationRequest } from '../src/api/verification'
import type { ModerationCase } from '../src/api/moderationActions'

const interval = 12 * 3600000
const stampKey = (id = author) => `poidem:verification-invitation:v2:${id}`
const request = (): VerificationRequest => ({ id: author, state: 'pending', version: 1, created_at: new Date().toISOString(), submitted_at: new Date().toISOString(), expires_at: '2099-01-01T10:00:00Z', reviewed_at: null, instruction: 'Покажи открытую ладонь рядом с лицом', reason: null, reason_code: null, consent_version: 'synthetic-only' })
const prompt = (page: Page) => page.getByRole('dialog', { name: 'Подтверди своё фото', exact: true })
async function setup(page: Page, identity = author) {
  const model = scenario()
  await model.install(page, identity)
  const data = { value: { photo_id: identity, available: true, state: 'unverified', photo_verified: false, consent_version: 'synthetic-only', consent_text: 'Синтетическое согласие браузерного теста', request: null, retention: { pending_hours: 72, reviewed_hours: 0 } } as VerificationState,
    rows: [] as ModerationCase[], restricted: false, publications: 0, responses: 0, creations: 0, statusReads: 0,
    own: { ...model.plan(author), publication_status: 'draft', allowed_actions: ['edit', 'cancel', 'publish'] }, canRespond: true }
  await page.route('**/api/v1/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (path === '/api/v1/me/photo-verification') { data.statusReads++; return route.fulfill({ json: data.value }) }
    if (path === '/api/v1/me/moderation') return route.fulfill({ json: { restricted: data.restricted, items: data.rows } })
    if (path.endsWith('/capacity') && !data.canRespond) return route.fulfill({ json: { count: 15, remaining: 0, maximum: 15, can_respond: false, own_response_id: null } })
    if (path.endsWith('/responses') && req.method() === 'POST') data.responses++
    if (path === '/api/v1/plans' && req.method() === 'POST') data.creations++
    if (identity === author) {
      if (path === '/api/v1/me/plans') return route.fulfill({ json: { items: [data.own], next_cursor: null } })
      if (path === '/api/v1/me/activity') return route.fulfill({ json: { items: [{ key: `plan:${planId}`, kind: 'plan', plan_id: planId, plan: data.own, hidden: false, archived: false }], next_cursor: null } })
      if (path.endsWith('/publish') && req.method() === 'POST') {
        data.publications++; data.own = { ...data.own, publication_status: 'published', allowed_actions: ['edit', 'cancel'] }
        return route.fulfill({ json: { plan: data.own } })
      }
    }
    return route.fallback()
  })
  return data
}
async function recent(page: Page, identity = author) { await page.addInitScript(key => localStorage.setItem(key, String(Date.now())), stampKey(identity)) }

test('entry: first display, rolling 12h, no in-session timer or route/polling repeats', async ({ page }) => {
  await page.clock.install()
  const data = await setup(page)
  await launch(page, '/home')
  await expect(prompt(page)).toBeVisible()
  const displayedAt = await page.evaluate(key => Number(localStorage.getItem(key)), stampKey())
  expect(displayedAt).toBeGreaterThan(0)
  await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
  await page.getByRole('link', { name: 'Найти', exact: true }).last().click()
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(page.getByRole('heading', { name: 'Найти планы' })).toBeVisible()
  await expect(prompt(page)).toHaveCount(0)
  await page.clock.setFixedTime(new Date(displayedAt + interval - 1))
  await launch(page, '/home')
  await expect(page.locator('.profile-link')).toContainText('Тестовый автор')
  await expect.poll(() => data.statusReads).toBeGreaterThan(0)
  await expect(prompt(page)).toHaveCount(0)
  await page.clock.setFixedTime(new Date(displayedAt + interval + 1))
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(prompt(page)).toHaveCount(0)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(prompt(page)).toBeVisible()
})

test('timestamps are isolated by verified UUID; blocked storage uses session memory', async ({ page }) => {
  await setup(page)
  await launch(page, '/home')
  await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
  await page.goto('about:blank'); await page.unrouteAll({ behavior: 'wait' })
  await setup(page, responder); await launch(page, '/home')
  await expect(prompt(page)).toBeVisible()
  await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
  expect(await page.evaluate(() => Object.keys(localStorage).filter(key => key.includes('verification-invitation:v2:')).length)).toBe(2)
})

test('another tab displaying the entry prompt consumes an in-flight reminder', async ({ page, context }) => {
  await setup(page)
  const second = await context.newPage()
  await setup(second)
  let release!: () => void, reads = 0
  const ready = new Promise<void>(resolve => { release = resolve })
  await second.route('**/api/v1/me/photo-verification', async route => { reads++; await ready; return route.fallback() })
  await launch(second, '/home')
  await expect.poll(() => reads).toBeGreaterThan(0)
  await launch(page, '/home')
  await expect(prompt(page)).toBeVisible()
  release()
  await expect(second.locator('.profile-link')).toContainText('Тестовый автор')
  await expect(prompt(second)).toHaveCount(0)
  await second.close()
})

test('storage unavailable: memory prevents repeated display in the mounted session', async ({ page }) => {
  await page.addInitScript(() => { Storage.prototype.getItem = () => { throw new DOMException('blocked', 'SecurityError') }; Storage.prototype.setItem = () => { throw new DOMException('blocked', 'SecurityError') } })
  await setup(page); await launch(page, '/home')
  await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
  await page.getByRole('link', { name: 'Найти', exact: true }).last().click()
  await page.getByRole('link', { name: 'Главная', exact: true }).last().click()
  await expect(prompt(page)).toHaveCount(0)
})

test('publish: context ignores entry interval, duplicate intent sends exactly one command', async ({ page }) => {
  await recent(page)
  const data = await setup(page)
  await launch(page, '/plans?tab=own')
  await page.getByRole('button', { name: 'Опубликовать', exact: true }).dblclick()
  await expect(prompt(page)).toHaveCount(1)
  expect(data.publications).toBe(0)
  await prompt(page).getByRole('button', { name: 'Опубликовать без проверки', exact: true }).dblclick()
  await expect.poll(() => data.publications).toBe(1)
  await expect(page.getByText('Опубликован', { exact: true })).toBeVisible()
  expect(data.creations).toBe(0)
})

test('a late prompt check cannot publish after leaving and returning to the same draft', async ({ page }) => {
  await recent(page)
  const data = await setup(page)
  await launch(page, '/plans?tab=own')
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/v1/me/photo-verification', async route => {
    await delayed
    await route.fulfill({ json: { ...data.value, available: false } })
  }, { times: 1 })
  const publish = page.getByRole('button', { name: 'Опубликовать', exact: true })
  const check = page.waitForRequest('**/api/v1/me/photo-verification')
  await publish.click()
  await check
  await page.getByRole('button', { name: 'Отклики', exact: true }).click()
  await expect(publish).toHaveCount(0)
  await page.getByRole('button', { name: 'Мои идеи', exact: true }).click()
  await expect(publish).toBeVisible()
  const response = page.waitForResponse('**/api/v1/me/photo-verification')
  release()
  await (await response).finished()
  await publish.click()
  await expect(prompt(page)).toBeVisible()
  expect(data.publications).toBe(0)
})

test('a late response from the previous account cannot disable the next account', async ({ page }) => {
  await setup(page, responder)
  await launch(page, `/people/${planId}`)
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  const path = `**/api/v1/plans/${planId}/responses`
  await page.route(path, async route => {
    await delayed
    await route.fulfill({ status: 409, json: { error: { code: 'PLAN_CHANGED', message: 'Старая команда' } } })
  })
  const button = page.getByRole('button', { name: 'Пойдём?' })
  await button.click()
  const submitted = page.waitForRequest(path)
  await prompt(page).getByRole('button', { name: 'Отправить отклик без проверки' }).click()
  await submitted
  const other = '00000000-0000-4000-8000-000000000303'
  await setup(page, other)
  const ready = page.waitForResponse(r => r.url().endsWith('/capacity') && r.request().headers()['x-account-context'] === other)
  await page.evaluate(() => {
    history.replaceState(history.state, '', '#tgWebAppData=second-synthetic-launch')
    window.dispatchEvent(new Event('poidem:telegram-ready'))
  })
  await ready
  const response = page.waitForResponse(path)
  release()
  await (await response).finished()
  await expect(button).toBeEnabled()
  await button.click()
  await expect(prompt(page)).toBeVisible()
  await expect(page.getByText('Старая команда')).toHaveCount(0)
})

test('response: context appears on each new intent, close never sends and continue sends once', async ({ page }) => {
  await recent(page, responder)
  const data = await setup(page, responder)
  await launch(page, `/people/${planId}`)
  await page.getByRole('button', { name: 'Пойдём?' }).dblclick()
  await expect(prompt(page)).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(prompt(page)).toHaveCount(0)
  expect(data.responses).toBe(0)
  await page.getByRole('button', { name: 'Пойдём?' }).click()
  await prompt(page).getByRole('button', { name: 'Отправить отклик без проверки' }).dblclick()
  await expect.poll(() => data.responses).toBe(1)
  await expect(page.getByText('Ожидает ответа', { exact: true })).toBeVisible()
})

test('verification opens terms without camera; returning keeps saved draft and never publishes', async ({ page }) => {
  const data = await setup(page)
  await launch(page, '/plans?tab=own')
  // Entry reminder is consumed once; the next action has its own compact dialog.
  await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
  await page.getByRole('button', { name: 'Опубликовать', exact: true }).click()
  await prompt(page).getByRole('button', { name: 'Подтвердить фото', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/photo-verification$/)
  await expect(page.getByRole('checkbox')).not.toBeChecked()
  await expect(page.getByRole('button', { name: 'Открыть камеру' })).toBeDisabled()
  await expect(page.locator('video')).toHaveCount(0)
  expect(data.publications).toBe(0); expect(data.creations).toBe(0)
  await page.getByRole('link', { name: 'Назад', exact: true }).click()
  await expect(page).toHaveURL(/\/plans\?tab=own$/)
  await expect(page.getByText(data.own.title, { exact: true })).toBeVisible()
  expect(data.own.publication_status).toBe('draft')
  await expect(prompt(page)).toHaveCount(0)
})

test('entry does not interrupt a form or steal its focus', async ({ page }) => {
  await setup(page)
  await launch(page, '/create')
  await page.getByRole('textbox', { name: 'Название плана' }).fill('Сохранить введённый текст')
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(prompt(page)).toHaveCount(0)
  await expect(page.getByRole('textbox', { name: 'Название плана' })).toBeFocused()
  await expect(page.getByRole('textbox', { name: 'Название плана' })).toHaveValue('Сохранить введённый текст')
})

test('a late entry status cannot stack over an existing dialog or appear after it closes', async ({ page }) => {
  await setup(page)
  let release!: () => void
  const ready = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/v1/me/photo-verification', async route => { await ready; return route.fallback() })
  await launch(page, '/plans?tab=own')
  await page.getByLabel('Действия со своим планом').click()
  await page.getByRole('button', { name: 'Отменить план', exact: true }).click()
  const cancellation = page.getByRole('dialog', { name: 'Отменить план?' })
  await expect(cancellation).toBeVisible()
  release()
  await expect(page.getByRole('dialog')).toHaveCount(1)
  await cancellation.getByRole('button', { name: 'Понятно' }).click()
  await expect(prompt(page)).toHaveCount(0)
})

test('simultaneous entry and publication use one contextual dialog and record the real display', async ({ page }) => {
  const data = await setup(page)
  let release!: () => void, reads = 0
  const ready = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/v1/me/photo-verification', async route => { reads++; await ready; return route.fallback() })
  await launch(page, '/plans?tab=own')
  await expect.poll(() => reads).toBeGreaterThan(0)
  await page.getByRole('button', { name: 'Опубликовать', exact: true }).click()
  await expect.poll(() => reads).toBeGreaterThan(1)
  release()
  await expect(page.getByRole('dialog')).toHaveCount(1)
  await expect(prompt(page).getByRole('button', { name: 'Опубликовать без проверки' })).toBeVisible()
  expect(await page.evaluate(key => Number(localStorage.getItem(key)), stampKey())).toBeGreaterThan(0)
  await page.keyboard.press('Escape')
  await expect(prompt(page)).toHaveCount(0)
  expect(data.publications).toBe(0)
})

test('missing authorization or saved profile photo never shows a promotion', async ({ page }) => {
  await setup(page)
  await page.goto('/home')
  await expect(page.locator('.profile-link')).toContainText('Моя анкета')
  await expect(prompt(page)).toHaveCount(0)
  await page.route('**/api/v1/auth/telegram', route => route.fulfill({ json: { user: { id: author }, csrf_token: 'synthetic-only', authorization: { method: 'telegram_init_data', verified_at: new Date().toISOString() }, profile: null } }))
  await launch(page, '/home')
  await expect(prompt(page)).toHaveCount(0)
})

test('chat is never interrupted by the entry invitation', async ({ page }) => {
  const model = scenario({ matched: true })
  await model.install(page, responder)
  await page.route('**/api/v1/me/photo-verification', route => route.fulfill({ json: { photo_id: responder, available: true, state: 'unverified', photo_verified: false, request: null } }))
  await page.route('**/api/v1/me/moderation', route => route.fulfill({ json: { restricted: false, items: [] } }))
  await launch(page, '/match/00000000-0000-4000-8000-000000002001/chat')
  const input = page.getByRole('textbox', { name: 'Сообщение' })
  await input.fill('Не прерывать переписку')
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(input).toHaveValue('Не прерывать переписку')
  await expect(prompt(page)).toHaveCount(0)
})

test('large text and safe area keep both actions reachable in a short viewport', async ({ page }) => {
  await setup(page, responder)
  await page.setViewportSize({ width: 320, height: 460 })
  await launch(page, `/people/${planId}`)
  await page.getByRole('button', { name: 'Пойдём?' }).click()
  await page.evaluate(() => { document.documentElement.style.fontSize = '125%'; document.documentElement.style.setProperty('--app-safe-top', '30px'); document.documentElement.style.setProperty('--app-safe-bottom', '24px') })
  const secondary = prompt(page).getByRole('button', { name: 'Отправить отклик без проверки' })
  await secondary.scrollIntoViewIfNeeded()
  await expect(secondary).toBeInViewport()
  await expect(secondary).toHaveCSS('color', 'rgb(85, 7, 7)')
  await expect(prompt(page).locator('.photo-prompt-card')).toHaveCSS('background-color', 'rgb(184, 228, 255)')
  await expect(prompt(page).getByRole('button', { name: 'Подтвердить фото', exact: true })).toHaveCSS('color', 'rgb(255, 255, 255)')
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
})

for (const state of ['pending', 'approved', 'disabled', 'required'] as const) test(`${state}: invitation never replaces actual status or restriction`, async ({ page }) => {
  const data = await setup(page, responder)
  if (state === 'pending') data.value = { ...data.value, state: 'pending', request: request() }
  if (state === 'approved') data.value = { ...data.value, state: 'verified', photo_verified: true }
  if (state === 'disabled') data.value.available = false
  if (state === 'required') { data.restricted = true; data.rows = [{ id: author, case_id: author, action: 'require_photo', reason: 'Нужно заменить фотографию', active: true } as ModerationCase]; data.canRespond = false }
  await launch(page, '/home')
  await expect.poll(() => data.statusReads).toBeGreaterThan(0)
  await expect(prompt(page)).toHaveCount(0)
  await page.getByRole('link', { name: 'Найти', exact: true }).last().click()
  await page.getByRole('link', { name: /Выбрать план/ }).click()
  const action = page.getByRole('button', { name: 'Пойдём?' })
  if (state === 'required') { await expect(action).toBeDisabled(); expect(data.responses).toBe(0) }
  else { await action.click(); await expect.poll(() => data.responses).toBe(1) }
  await expect(prompt(page)).toHaveCount(0)
})

test('rejected and expired use the existing reason/retry screen; new photo uses current server state', async ({ page }) => {
  const data = await setup(page)
  data.value = { ...data.value, state: 'rejected', request: { ...request(), state: 'rejected', reason: 'Лицо плохо видно' } }
  await launch(page, '/home')
  await prompt(page).getByRole('button', { name: 'Подтвердить фото', exact: true }).click()
  await expect(page.getByText('Лицо плохо видно', { exact: true })).toBeVisible()
  data.value = { ...data.value, state: 'unverified', request: { ...request(), state: 'expired', reason_code: 'timeout' } }
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(page.getByText('Срок заявки истёк.', { exact: false })).toBeVisible()
  data.value = { ...data.value, state: 'invalidated', request: { ...request(), state: 'expired', reason_code: 'photo_changed' } }
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(page.getByText('Проверка недействительна после смены фотографии')).toBeVisible()
})

test('pending refresh closes a stale prompt without sending; quota full has priority', async ({ page }) => {
  const data = await setup(page, responder)
  await launch(page, `/people/${planId}`)
  await page.getByRole('button', { name: 'Пойдём?' }).click()
  await expect(prompt(page)).toBeVisible()
  data.value = { ...data.value, state: 'pending', request: request() }
  await page.evaluate(() => window.dispatchEvent(new Event('poidem:foreground-refresh')))
  await expect(prompt(page)).toHaveCount(0)
  expect(data.responses).toBe(0)
  data.canRespond = false
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('button', { name: 'Пойдём?' })).toBeDisabled()
  await expect(page.getByText('На план уже ожидают ответа 15 человек')).toBeVisible()
})

test('browser/Telegram Back, close and backdrop cancel the intent and restore focus', async ({ page }) => {
  const data = await setup(page, responder)
  await launch(page, `/people/${planId}`)
  const action = page.getByRole('button', { name: 'Пойдём?' })
  for (const method of ['back', 'telegram', 'close', 'backdrop']) {
    await action.click(); await expect(prompt(page)).toBeVisible()
    if (method === 'back') await page.goBack()
    if (method === 'telegram') await page.evaluate(() => window.dispatchEvent(new Event('poidem:overlay-back', { cancelable: true })))
    if (method === 'close') await prompt(page).getByRole('button', { name: 'Закрыть приглашение' }).click()
    if (method === 'backdrop') await page.mouse.click(2, 2)
    await expect(prompt(page)).toHaveCount(0)
    await expect(page).toHaveURL(new RegExp(`/people/${planId}`))
    await expect(action).toBeFocused()
    expect(data.responses).toBe(0)
  }
})

test('synthetic screenshots: entry, publish, respond at mobile and desktop widths', async ({ page }, info) => {
  await setup(page)
  for (const width of [320, 375, 390, 430, 1366, 1920]) {
    await page.setViewportSize({ width, height: width < 700 ? 740 : 900 })
    await page.addInitScript(key => localStorage.removeItem(key), stampKey())
    await launch(page, '/home')
    await expect(prompt(page)).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(1)
    await page.screenshot({ path: info.outputPath(`entry-${width}.png`) })
    await prompt(page).getByRole('button', { name: 'Позже', exact: true }).click()
    await page.getByRole('link', { name: 'Мои планы', exact: true }).last().click()
    await page.getByRole('button', { name: 'Опубликовать', exact: true }).click()
    const secondary = prompt(page).getByRole('button', { name: 'Опубликовать без проверки' })
    await expect(secondary).toBeInViewport()
    expect(await secondary.evaluate(node => node.getBoundingClientRect().height)).toBeGreaterThanOrEqual(48)
    await page.screenshot({ path: info.outputPath(`publish-${width}.png`) })
    await page.keyboard.press('Escape')
  }
  await page.goto('about:blank'); await page.unrouteAll({ behavior: 'wait' }); await setup(page, responder)
  for (const width of [320, 375, 390, 430, 1366, 1920]) {
    await page.setViewportSize({ width, height: width < 700 ? 740 : 900 })
    await launch(page, `/people/${planId}`)
    await page.getByRole('button', { name: 'Пойдём?' }).click()
    await expect(prompt(page).getByRole('button', { name: 'Отправить отклик без проверки' })).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    await page.screenshot({ path: info.outputPath(`respond-${width}.png`) })
    await page.keyboard.press('Escape')
  }
})

test('required correction stays visible when collection or camera is unavailable, with a review path', async ({ page }, info) => {
  const data = await setup(page)
  data.rows = [{ id: author, case_id: author, action: 'require_photo', label: 'Нужно заменить и подтвердить фото', reason: 'Основное фото нужно заменить', created_at: new Date().toISOString(), expires_at: null, version: 2, case_version: 2, active: true, lifted: false, progress: 'Нужно заменить фото', next_actor: 'Ты', review_requested: false, plan_id: null, history: [] }]
  data.value.available = false
  for (const width of [320, 360, 375]) {
    await page.setViewportSize({ width, height: 740 })
    await launch(page, '/profile'); await page.getByRole('button', { name: 'Продолжить', exact: true }).click()
    await expect(prompt(page)).toHaveCount(0)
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

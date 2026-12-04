import { test, expect, type Page } from '@playwright/test'
import { author, responder, launch, scenario, planId, matchId } from './connectionScenario'

const draftKey = `poidem:profile-draft:v1:${responder}`
const fields = { name: 'Черновик участника', age: '24', gender: 'woman', preference: 'any', bio: 'Текст только для браузерного теста', interests: ['Искусство', 'Кофе', 'Прогулки'] }
const profile = () => ({ user_id: responder, name: 'Тестовый участник', age: 24, gender_code: 'woman', preference_code: 'any', bio: 'Тест', photo: { id: responder, url: '/images/gallery.jpeg' }, interest_ids: ['art', 'coffee', 'walks'], version: 2, moderation_status: 'not_submitted' })
async function setup(page: Page) {
  await scenario().install(page, responder)
  await launch(page, '/profile')
  // Includes browser startup and the two-request login handshake; the client
  // itself permits 10 seconds per request. Still require actual verified UI.
  await expect(page.getByText('Вход через Telegram', { exact: true })).toBeVisible({ timeout: 15000 })
}
async function secondStep(page: Page) {
  await page.locator('input[name=name]').fill(fields.name)
  await page.getByRole('button', { name: 'Продолжить', exact: true }).click()
  await page.locator('textarea[name=bio]').fill(fields.bio)
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).scrollIntoViewIfNeeded()
}

for (const width of [320, 360, 375]) test(`expired login at bottom of filled profile opens focused explanation at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: 740 })
  await setup(page); await secondStep(page)
  await page.route('**/api/v1/me/navigation', route => route.fulfill({ status: 401, json: { error: { code: 'AUTH_REQUIRED', message: 'Вход необходим' } } }))
  await page.route('**/api/v1/auth/telegram', route => route.fulfill({ status: 401, json: { error: { code: 'TELEGRAM_AUTH_EXPIRED', message: 'Вход устарел' } } }))
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.locator('#profile-save-reason')).toBeVisible()
  const save = page.getByRole('button', { name: 'Сохранить анкету', exact: true })
  await save.click()
  await page.getByRole('dialog').getByRole('button', { name: 'Повторить вход', exact: true }).click()
  await expect(page.getByText('Вход устарел — открой приложение заново', { exact: false })).toBeVisible()
  await save.click()
  const modal = page.getByRole('dialog')
  await expect(modal.getByRole('heading')).toHaveText('Нужно повторить вход')
  await expect(modal).toContainText('Вход через Telegram устарел. Закрой мини-приложение и открой его заново, чтобы сохранить анкету')
  await expect(modal.getByRole('button', { name: 'Повторить вход', exact: true })).toHaveCount(0)
  expect(await modal.evaluate(el => el.contains(document.activeElement))).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.screenshot({ path: `../.local/action-feedback/${info.project.name || 'chromium'}-expired-${width}.png` })
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
  await expect(save).toBeFocused()
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
  await save.click()
  expect(await page.evaluate(() => !window.dispatchEvent(new Event('poidem:overlay-back', { cancelable: true })))).toBe(true)
  await expect(modal).toHaveCount(0)
  await expect(save).toBeFocused()
})

test('401 during saving opens explanation immediately and preserves the mounted editor', async ({ page }) => {
  await setup(page); await secondStep(page)
  let writes = 0
  await page.route('**/api/v1/me/profile', route => { writes++; return route.fulfill({ status: 401, json: { error: { code: 'AUTH_REQUIRED', message: 'Сессия завершилась' } } }) })
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('Сессия завершилась')
  await page.getByRole('dialog').getByRole('button', { name: 'Вернуться к анкете' }).click()
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
  expect(writes).toBe(1)
})

test('authorization window remains usable with a short viewport and larger text', async ({ page }) => {
  await setup(page); await secondStep(page)
  await page.setViewportSize({ width: 320, height: 400 })
  await page.addStyleTag({ content: '.action-feedback-modal p { font-size: 20px; line-height: 1.6; }' })
  await page.route('**/api/v1/me/profile', route => route.fulfill({ status: 401, json: { error: { code: 'AUTH_REQUIRED', message: 'Сессия завершилась' } } }))
  const save = page.getByRole('button', { name: 'Сохранить анкету', exact: true })
  await save.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  const bounds = await dialog.boundingBox()
  expect(bounds && bounds.x >= 0 && bounds.x + bounds.width <= 320 && bounds.y >= 0 && bounds.y + bounds.height <= 400).toBe(true)
  const close = dialog.getByRole('button', { name: 'Вернуться к анкете' })
  await close.scrollIntoViewIfNeeded()
  await expect(close).toBeInViewport()
  await close.click()
  await expect(save).toBeFocused()
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
})

test('unavailable browser storage does not promise recovery after closing', async ({ page }) => {
  await page.addInitScript(() => { Storage.prototype.setItem = () => { throw new DOMException('Disabled', 'SecurityError') } })
  await setup(page); await secondStep(page)
  await page.route('**/api/v1/me/profile', route => route.fulfill({ status: 401, json: { error: { code: 'AUTH_REQUIRED', message: 'Сессия завершилась' } } }))
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('Сохранение после закрытия не гарантируется')
  await expect(page.getByRole('dialog')).not.toContainText('сохранены на этом устройстве на 24 часа')
})

test('draft survives reopen only after same account verification, without photo or credentials, and clears on success', async ({ page }) => {
  await setup(page); await secondStep(page)
  const raw = await page.evaluate(key => localStorage.getItem(key), draftKey)
  expect(raw).toContain(fields.bio)
  expect(raw).not.toMatch(/photoId|data:image|\/images\/|csrf|initData|synthetic-browser|user_id/)
  await page.reload()
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
  await expect(page.getByText('Текстовый черновик восстановлен на этом устройстве.', { exact: false })).toBeVisible()
  // Finish the old synthetic account's requests before changing its server fixture.
  // Otherwise an old foreground GET can hit the next account's strict header assertion.
  await page.goto('about:blank')
  await page.unrouteAll({ behavior: 'wait' })
  await scenario().install(page, author)
  await launch(page, '/profile')
  await expect(page.locator('input[name=name]')).toHaveValue('Тестовый автор')
  await page.goto('about:blank')
  await page.unrouteAll({ behavior: 'wait' })
  await scenario().install(page, responder)
  await launch(page, '/profile')
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
  await page.route('**/api/v1/me/profile', route => route.fulfill({ json: { profile: profile() } }))
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).click()
  await expect(page).toHaveURL(/\/home/)
  expect(await page.evaluate(key => localStorage.getItem(key), draftKey)).toBeNull()
})

test('restored earlier-step error returns to name and scrolls to the field', async ({ page }) => {
  await scenario().install(page, responder)
  await page.addInitScript(({ key, f }) => localStorage.setItem(key, JSON.stringify({ fields: { ...f, name: '' }, step: 2, needsPhoto: false, version: 1, savedAt: Date.now() })), { key: draftKey, f: fields })
  await launch(page, '/profile')
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).click()
  await expect(page.locator('input[name=name]')).toBeFocused()
  await expect(page.getByText('Укажи имя: от 1 до 40 символов')).toBeInViewport()
})

for (const status of [403, 503]) test(`profile ${status} preserves input and shows server error without expired-login modal`, async ({ page }) => {
  await setup(page); await secondStep(page)
  await page.route('**/api/v1/me/profile', route => route.fulfill({ status, json: { error: { code: status === 403 ? 'PROFILE_RESTRICTED' : 'SERVICE_UNAVAILABLE', message: status === 403 ? 'Действие ограничено сервером' : 'Сервис временно недоступен' } } }))
  await page.getByRole('button', { name: 'Сохранить анкету', exact: true }).click()
  await expect(page.locator('.action-reason[role=alert]')).toContainText(status === 403 ? 'Действие ограничено сервером' : 'Сервис временно недоступен')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('textarea[name=bio]')).toHaveValue(fields.bio)
  await expect(page.getByRole('button', { name: 'Сохранить анкету', exact: true })).toBeEnabled()
})

test('network failure permits explicit retry, slow save prevents duplicate requests', async ({ page }) => {
  await setup(page); await secondStep(page)
  let requests = 0, failing = true
  await page.route('**/api/v1/me/profile', async route => {
    requests++
    if (failing) return route.abort('failed')
    await new Promise(resolve => setTimeout(resolve, 700))
    return route.fulfill({ json: { profile: profile() } })
  })
  const save = page.getByRole('button', { name: 'Сохранить анкету', exact: true })
  await save.click()
  await expect(page.locator('.action-reason[role=alert]')).toContainText('Не удалось связаться с сервером')
  failing = false
  await save.evaluate(el => { (el as HTMLButtonElement).click(); (el as HTMLButtonElement).click() })
  await expect(page.getByRole('button', { name: 'Сохраняем…', exact: false })).toBeDisabled()
  await expect(page).toHaveURL(/\/home/)
  expect(requests).toBe(2)
})

test('photo reading prevents save and its draft never includes the selected photo', async ({ page }) => {
  await page.addInitScript(() => {
    const read = FileReader.prototype.readAsDataURL
    FileReader.prototype.readAsDataURL = function(file) { setTimeout(() => read.call(this, file), 1000) }
  })
  await setup(page); await secondStep(page)
  const image = await page.request.get('/images/gallery.jpeg')
  await page.locator('input[type=file]').setInputFiles({ name: 'synthetic-fixture.jpg', mimeType: 'image/jpeg', buffer: await image.body() })
  await expect(page.locator('.form-actions button[type=submit]')).toBeDisabled()
  await expect(page.locator('.form-actions button[type=submit]')).toHaveText('Читаем фото…')
  await expect(page.getByRole('button', { name: 'Сохранить анкету', exact: true })).toBeEnabled()
  await page.reload()
  await expect(page.getByText('Выбранное ранее фото нужно добавить заново.', { exact: false })).toBeVisible()
  expect(await page.evaluate(key => localStorage.getItem(key), draftKey)).not.toContain('data:image')
})

test('quota stays beside disabled creation action, and content errors remain focusable', async ({ page }) => {
  await scenario().install(page, responder)
  await page.route('**/api/v1/me/quotas', route => route.fulfill({ json: { maximum: 3, used: 3, remaining: 0, day: '2099-01-01', time_zone: 'Europe/Moscow' } }))
  await launch(page, '/create')
  await expect(page.locator('.form-intro .plan-limit')).toContainText('0 из 3')
  await page.locator('input[name=title]').fill('Прогулка в парке')
  await expect(page.locator('input[name=title]')).toHaveValue('Прогулка в парке')
  await page.locator('input[name=date]').fill('2099-01-02')
  await page.locator('input[name=time]').fill('15:00')
  await page.getByRole('textbox', { name: 'Название места' }).fill('Парк')
  await page.getByRole('textbox', { name: 'Адрес', exact: true }).fill('Тестовая улица, 1')
  await page.getByRole('button', { name: 'Посмотреть план', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Сохранить план', exact: true })).toBeDisabled()
  await expect(page.locator('form .action-reason')).toContainText('Дневной лимит создания планов достигнут')
  await page.getByRole('button', { name: 'Изменить', exact: true }).click()
  await page.locator('input[name=title]').fill('Стриптиз-клуб')
  await page.getByRole('button', { name: 'Посмотреть план', exact: true }).click()
  await expect(page.locator('input[name=title]')).toBeFocused()
})

test('response status race refreshes capacity without retrying a forbidden command', async ({ page }) => {
  await scenario().install(page, responder)
  let sent = 0, capacityReads = 0
  await page.route(`**/api/v1/plans/${planId}/capacity`, async route => { capacityReads++; await route.fallback() })
  await page.route(`**/api/v1/plans/${planId}/responses`, route => { sent++; return route.fulfill({ status: 409, json: { error: { code: 'PLAN_CLOSED', message: 'План уже закрыт' } } }) })
  await launch(page, `/people/${planId}`)
  await page.getByRole('button', { name: 'Пойдём?', exact: true }).click()
  await expect(page.getByText('План уже закрыт', { exact: true }).first()).toBeVisible()
  await expect.poll(() => capacityReads).toBeGreaterThan(1)
  expect(sent).toBe(1)
})

test('changed chat permission keeps draft and refreshes actual state without resending', async ({ page }) => {
  await scenario({ matched: true }).install(page, responder)
  let sent = 0, readable = true
  await page.route(`**/api/v1/matches/${matchId}/messages`, async route => {
    if (route.request().method() !== 'POST') return route.fallback()
    sent++; readable = false
    return route.fulfill({ status: 409, json: { error: { code: 'CHAT_UNAVAILABLE', message: 'Переписка недоступна' } } })
  })
  await page.route(`**/api/v1/matches/${matchId}/chat`, async route => readable ? route.fallback() : route.fulfill({ json: { match_id: matchId, last_sequence: 0, last_read_sequence: 0, other_last_read_sequence: 0, unread_count: 0, can_send: false, meeting_cancelled: false, archived: false } }))
  await launch(page, `/match/${matchId}/chat`)
  await page.locator('#chat-text').fill('Тестовый черновик сообщения')
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  await expect(page.locator('#chat-text')).toBeDisabled()
  await expect(page.locator('#chat-text')).toHaveValue('Тестовый черновик сообщения')
  expect(sent).toBe(1)
})

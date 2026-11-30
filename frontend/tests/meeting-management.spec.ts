import { expect, test, type Page } from '@playwright/test'
import { author, responder, matchId, scenario, launch } from './connectionScenario'
import type { MeetingManagement, ProposalInput } from '../src/api/meetings'

async function install(page: Page, viewer = author) {
  const base = scenario({ matched: true })
  await base.install(page, viewer)
  const current = { starts_at: new Date(Date.now() + 3600000).toISOString(), time_zone: 'Europe/Moscow', place: 'Музей · Тестовый адрес', place_name: 'Музей', place_address: 'Тестовый адрес' }
  const state = {
    value: { match_id: matchId, version: 1, server_time: new Date().toISOString(), remaining_seconds: 3600, late_cancellation_seconds: 7200, current, original: { ...current }, cancellation: null, allowed_actions: ['cancel', 'propose'], proposal: null, events: [], next_cursor: null } as MeetingManagement,
    writes: [] as { action: string; body: Record<string, unknown> }[], verification: 'unverified', available: true, fail: false,
  }
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === '/api/v1/admin/session') return json({ error: { code: 'ADMIN_REQUIRED', message: 'Доступ ограничен' } }, 403)
    if (path === '/api/v1/me/photo-verification') return json({ photo_id: viewer, available: state.available, state: state.verification, photo_verified: state.verification === 'verified', consent_version: 'synthetic-only', consent_text: 'Синтетические условия теста', request: null })
    if (path === `/api/v1/matches/${matchId}`) return json({ match: { ...base.match(viewer), starts_at: state.value.current.starts_at, place: state.value.current.place, meeting_cancelled: !!state.value.cancellation } })
    if (path === `/api/v1/matches/${matchId}/meeting`) return json(state.value)
    const action = path.replace(`/api/v1/matches/${matchId}/`, '')
    if (request.method() === 'POST' && (['cancel', 'cannot-attend', 'proposals'].includes(action) || action.includes('/decision'))) {
      expect(request.headers()['x-csrf-token']).toBe('synthetic-only')
      const body = request.postDataJSON(); state.writes.push({ action, body })
      if (state.fail) return json({ error: { code: 'MEETING_CHANGED', message: 'Договорённость изменилась — открой подробности заново' } }, 409)
      if (action === 'cancel') { state.value.cancellation = { kind: 'late', at: new Date().toISOString(), actor_side: viewer === author ? 'author' : 'responder', reason: String(body.reason ?? '') }; state.value.allowed_actions = []; state.value.version++ }
      if (action === 'cannot-attend') { state.value.allowed_actions = []; state.value.events.push({ id: 'notice', kind: 'cannot_attend', actor_side: viewer === author ? 'author' : 'responder', created_at: new Date().toISOString(), details: {} }) }
      if (action === 'proposals') { const fields = body as ProposalInput; state.value.proposal = { id: 'proposal', version: 1, state: 'pending', actor_side: viewer === author ? 'author' : 'responder', previous: state.value.current, proposed: { ...fields, place: `${fields.place_name} · ${fields.place_address}` }, created_at: new Date().toISOString(), expires_at: state.value.current.starts_at }; state.value.allowed_actions = ['cancel'] }
      if (action.endsWith('/decision')) { const proposal = state.value.proposal!; proposal.state = body.decision === 'accept' ? 'accepted' : 'rejected'; if (body.decision === 'accept') state.value.current = proposal.proposed; state.value.allowed_actions = ['cancel', 'propose'] }
      return json(state.value)
    }
    return route.fallback()
  })
  return state
}

for (const viewer of [author, responder]) test(`either participant sees late warning and explicitly cancels: ${viewer}`, async ({ page }, info) => {
  const state = await install(page, viewer)
  await launch(page, `/match/${matchId}`)
  const management = page.getByRole('region', { name: 'Управление встречей' })
  await management.getByLabel('Действия со встречей').click()
  await management.getByRole('button', { name: 'Отказаться от встречи' }).click()
  const modal = page.getByRole('dialog', { name: 'Отказаться от встречи?' })
  await expect(modal).toContainText('Другой участник уже может быть в дороге')
  await expect(modal).toContainText('60 мин 0 сек')
  expect(state.writes).toHaveLength(0)
  await modal.getByLabel('Причина · необязательно').selectOption('plans_changed')
  await page.screenshot({ path: info.outputPath(`late-cancellation-${viewer === author ? 'author' : 'candidate'}.png`) })
  await modal.getByRole('button', { name: 'Подтвердить отмену' }).click()
  await expect(modal).toHaveCount(0)
  await expect(management).toContainText('Встреча отменена')
  expect(state.writes).toEqual([{ action: 'cancel', body: { expected_version: 1, reason: 'plans_changed' } }])
  await expect(page.getByRole('link', { name: /^Открыть чат/ })).toBeVisible()
})

test('transfer previews previous and new conditions before sending; backend error remains actionable', async ({ page }, info) => {
  const state = await install(page)
  await launch(page, `/match/${matchId}`)
  await page.getByLabel('Действия со встречей').click()
  await page.getByRole('button', { name: 'Предложить перенос', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Предложить перенос', exact: true })
  await dialog.getByLabel('Новые дата и время').fill('2099-06-20T18:30')
  await dialog.getByLabel('Название места').fill('Новая галерея')
  await dialog.getByLabel('Адрес', { exact: true }).fill('Примерная улица, 25')
  await dialog.getByRole('button', { name: 'Сравнить условия' }).click()
  await expect(dialog).toContainText('Сейчас')
  await expect(dialog).toContainText('Новая галерея · Примерная улица, 25')
  expect(state.writes).toHaveLength(0)
  await page.screenshot({ path: info.outputPath('transfer-comparison.png') })
  state.fail = true
  await dialog.getByRole('button', { name: 'Отправить предложение' }).click()
  await expect(dialog.getByRole('alert')).toContainText('Договорённость изменилась')
  state.fail = false
  await dialog.getByRole('button', { name: 'Отправить предложение' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Управление встречей' })).toContainText('Твоё предложение переноса')
})

test('only the second participant sees acceptance; after start notice preserves communication', async ({ page }) => {
  const state = await install(page, responder)
  state.value.proposal = { id: 'proposal', state: 'pending', version: 3, actor_side: 'author', previous: state.value.current, proposed: { ...state.value.current, place: 'Другой музей · Другой адрес' }, created_at: new Date().toISOString(), expires_at: state.value.current.starts_at }
  state.value.allowed_actions = ['accept_proposal', 'decline_proposal', 'cancel']
  await launch(page, `/match/${matchId}`)
  await page.getByRole('button', { name: 'Принять перенос', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Принять перенос?' })
  await expect(modal).toContainText('Другой музей')
  await modal.getByRole('button', { name: 'Подтвердить перенос' }).click()
  await expect(page.locator('.match-plan')).toContainText('Другой музей')
  state.value.proposal = null
  state.value.allowed_actions = ['cannot_attend']
  state.value.current.starts_at = new Date(Date.now() - 3600000).toISOString()
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByLabel('Действия со встречей').click()
  await page.getByRole('button', { name: 'Не смогу прийти', exact: true }).click()
  await page.getByRole('button', { name: 'Сообщить участнику', exact: true }).click()
  expect(state.value.cancellation).toBeNull()
  await expect(page.getByRole('link', { name: /^Открыть чат/ })).toBeVisible()
})

test('withdrawal explains the final result and moves outgoing response to history', async ({ page }) => {
  const mock = scenario()
  mock.state.attempts.push({ id: 'response-1', status: 'waiting', version: 1 })
  await mock.install(page, responder)
  let withdrawn = false, writes = 0
  await page.route('**/api/v1/me/responses?**', route => route.fulfill({ json: { items: mock.state.attempts.map(row => ({ ...mock.response(row, responder), ...(withdrawn ? { status: 'closed', display_status: 'withdrawn', profile: null } : {}) })), next_cursor: null } }))
  await page.route('**/api/v1/responses/response-1/withdraw', route => { withdrawn = true; writes++; expect(route.request().postDataJSON()).toEqual({ expected_version: 1 }); return route.fulfill({ json: { response: {} } }) })
  await launch(page, '/plans?tab=outgoing')
  await page.getByLabel('Действия с откликом').click()
  await page.getByRole('button', { name: 'Отозвать отклик', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('Повторно откликнуться на этот план нельзя')
  await page.getByRole('button', { name: 'Подтвердить отзыв' }).click()
  await expect(page.getByText('Ты отозвал отклик', { exact: true })).toBeVisible()
  expect(writes).toBe(1)
})

test('verification suggestion is voluntary, status-aware and never active while unavailable', async ({ page }, info) => {
  const state = await install(page)
  await launch(page, '/settings')
  await expect(page.getByText('Подтверди своё фото', { exact: true })).toBeVisible()
  await expect(page.getByText('Так другим будет проще доверять твоей анкете')).toBeVisible()
  await page.screenshot({ path: info.outputPath('verification-suggestion.png') })
  state.verification = 'pending'
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByText('Фото на проверке', { exact: true })).toBeVisible()
  await expect(page.getByText('Подтверди своё фото', { exact: true })).toHaveCount(0)
  state.verification = 'verified'
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.settings-rows').getByText('Фото подтверждено', { exact: true })).toBeVisible()
  state.verification = 'rejected'
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('link', { name: /попробовать ещё раз/ })).toBeVisible()
  state.available = false
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.settings-rows')).toContainText('Пока недоступно')
  await expect(page.getByRole('link', { name: /Подтвердить фото/ })).toHaveCount(0)
})

test('meeting controls and modal comparison fit narrow and desktop viewports', async ({ page }, info) => {
  test.setTimeout(120000)
  await install(page)
  const mobile = ['iphone-webkit', 'android-chrome'].includes(info.project.name)
  for (const width of mobile ? [320, 360, 390, 430] : [320, 360, 390, 430, 1366, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    await launch(page, `/match/${matchId}`)
    await page.getByLabel('Действия со встречей').click()
    await page.getByRole('button', { name: 'Отказаться от встречи', exact: true }).click()
    const dialog = page.getByRole('dialog')
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    expect(await dialog.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1)
    await expect(dialog.getByRole('button', { name: 'Подтвердить отмену' })).toBeInViewport()
    if ([390,1366].includes(width)) await page.screenshot({ path: info.outputPath(`cancellation-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
  }
})

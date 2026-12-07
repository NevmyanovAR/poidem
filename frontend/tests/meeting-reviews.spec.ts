import { moderationPage } from './helpers/moderationQueue'
import { expect, test, type Page } from '@playwright/test'
import { author, responder, matchId, planId, scenario, launch } from './connectionScenario'

const surveyId = '00000000-0000-4000-8000-000000009001'
const consent = 'Оценку и комментарий не увидит другой участник. Они будут доступны модераторам для рассмотрения обращений и контроля качества приложения'

async function reviews(page: Page) {
  await scenario({ matched: true }).install(page, responder)
  const row = { survey_id: surveyId, side: 'author', match_id: matchId, plan_id: planId, plan_title: 'Синтетическая встреча в галерее', author: { id: author, name: 'Синтетический автор' }, subject: { id: responder, name: 'Синтетический участник' }, rating: 1, comment: '<b>Текст синтетического отзыва без HTML</b>', has_comment: true, submitted_at: '2026-11-28T12:00:00Z', updated_at: '2026-11-28T12:00:00Z', meeting_starts_at: '2026-11-28T09:00:00Z', time_zone: 'Europe/Moscow', place: 'Галерея · Примерная улица, 1', meeting_cancelled: false, result: { result: 'conflicting', author_answered: true, responder_answered: true }, attention: false, note: '', version: 1, consent_version: 'meeting-review-moderation-v1', consented_at: '2026-11-28T12:00:00Z', reports: [], report_decisions: [], meeting_events: [], notes: [] as { created_at: string; text: string; attention: string }[] }
  const state = { row, writes: [] as unknown[], queries: [] as string[], unavailable: false }
  await page.route('**/api/v1/admin/**', route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === '/api/v1/admin/moderation/queue') return json(moderationPage('reviews', [{ id: `${surveyId}:author`, title: row.plan_title, state: 'attention' }]))
    if (path.endsWith('/session')) return json({ role: 'moderator', permissions: ['moderation'] })
    if (path === '/api/v1/admin/meeting-reviews') { state.queries.push(url.search); return json({ items: state.unavailable ? [] : [row], total: state.unavailable ? 0 : 1, next_offset: null }) }
    if (path === `/api/v1/admin/meeting-reviews/${surveyId}/author/note`) { const value = request.postDataJSON(); state.writes.push(value); expect(request.headers()['x-csrf-token']).toBe('synthetic-only'); row.note = value.note; row.attention = value.attention; row.version++; row.notes.push({ created_at: row.updated_at, text: value.note, attention: 'attention' }); return json(row) }
    if (path === `/api/v1/admin/meeting-reviews/${surveyId}/author`) return state.unavailable ? json({ error: { code: 'REVIEW_NOT_FOUND', message: 'Этот отзыв недоступен' } }, 404) : json(row)
    return route.fallback()
  })
  return state
}

test('moderator reads permitted review in existing drawer, confirms note and filters by participant', async ({ page }, info) => {
  const state = await reviews(page)
  await launch(page, '/admin?section=moderation&tab=reviews')
  await page.getByRole('button', { name: 'Открыть задачу', exact: true }).click()
  const drawer = page.getByRole('dialog', { name: 'Отзывы о встречах', exact: true })
  await expect(drawer).toContainText('<b>Текст синтетического отзыва без HTML</b>')
  await expect(drawer.locator('blockquote b')).toHaveCount(0)
  await expect(drawer).toContainText('Самоотчёты и отмена не устанавливают нарушение')
  await drawer.getByRole('checkbox', { name: 'Требует внимания' }).check()
  await drawer.getByLabel('Внутренний комментарий или решение').fill('Проверить только при наличии обращения')
  await drawer.getByRole('button', { name: 'Сохранить пометку', exact: true }).click()
  expect(state.writes).toHaveLength(0)
  await page.getByRole('dialog', { name: 'Сохранить пометку к отзыву?', exact: true }).getByRole('button', { name: 'Подтвердить пометку' }).click()
  await expect.poll(() => state.writes.length).toBe(1)
  await expect(drawer).toContainText('Требует внимания')
  expect(state.row.rating).toBe(1)
  expect(state.writes[0]).toEqual({ expected_version: 1, attention: true, note: 'Проверить только при наличии обращения' })
  await page.screenshot({ path: info.outputPath('review-detail.png') })
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Открыть задачу', exact: true }).click()
  await drawer.getByRole('button', { name: 'Отзывы об этом участнике' }).click()
  await expect(drawer).toHaveCount(0)
  await expect(page.getByLabel('Пользователь', { exact: true })).toHaveValue(responder)
  await expect.poll(() => state.queries.some(q => q.includes(`user=${responder}`))).toBe(true)
})

test('review drawer errors and responsive layout preserve the existing list and critical confirmation', async ({ page }, info) => {
  const state = await reviews(page)
  await launch(page, '/admin?section=moderation&tab=reviews')
  const mobile = ['iphone-webkit', 'android-chrome'].includes(info.project.name)
  for (const width of mobile ? [320,360,390,430] : [320,360,390,430,1366,1920]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByRole('button', { name: 'Открыть задачу' }).click()
    const drawer = page.getByRole('dialog', { name: 'Отзывы о встречах', exact: true })
    await expect(drawer.getByRole('button', { name: 'Сохранить пометку', exact: true })).toBeInViewport()
    expect(await drawer.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    if ([390,1366].includes(width)) await page.screenshot({ path: info.outputPath(`review-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
  }
  state.unavailable = true
  await page.getByRole('button', { name: 'Открыть задачу' }).click()
  await expect(page.locator('.admin-drawer [role=alert]')).toContainText('Этот отзыв недоступен')
  await page.getByRole('button', { name: 'К очереди' }).click()
})

test('meeting answer and rating save without a checkbox and show a brief privacy notice', async ({ page }) => {
  await scenario({ matched: true }).install(page, author)
  const state = { answer: null as Record<string, unknown> | null, writes: [] as Record<string, unknown>[] }
  const survey = () => ({ availability: 'available', can_answer: true, opens_at: new Date().toISOString(), closes_at: '2099-01-01T12:00:00Z', policy_version: 'D53-2h-1to5-optional-comment-edit7d', own_answer: state.answer, other_answered: false, result: { result: state.answer ? 'insufficient' : 'no_data', author_answered: !!state.answer, responder_answered: false }, review_consent_version: 'meeting-review-moderation-v1', review_consent_text: consent })
  await page.route(`**/api/v1/matches/${matchId}/survey`, route => route.fulfill({ json: survey() }))
  await page.route(`**/api/v1/matches/${matchId}/feedback`, route => { const body = route.request().postDataJSON(); state.writes.push(body); state.answer = { ...body, legacy_private: false, submitted: true, updated_at: new Date().toISOString() }; return route.fulfill({ json: survey() }) })
  await launch(page, `/match/${matchId}`)
  const panel = page.getByRole('region', { name: 'Итоги встречи' })
  await panel.getByRole('button', { name: 'Да', exact: true }).click()
  await expect(panel.getByRole('checkbox')).toHaveCount(0)
  await panel.getByRole('button', { name: 'Сохранить ответ' }).click()
  expect(state.writes).toEqual([{ met: true, rating: null, comment: null }])
  await panel.getByRole('button', { name: 'Изменить ответ' }).click()
  await panel.getByLabel('Твоя оценка встречи · необязательно').selectOption('2')
  await panel.getByLabel('Комментарий · необязательно').fill('Тестовый отзыв')
  await expect(panel).toContainText('Отзывы не видны другим участникам')
  await expect(panel.getByRole('button', { name: 'Сохранить ответ' })).toBeEnabled()
  await expect(panel.getByRole('checkbox')).toHaveCount(0)
  await panel.getByRole('button', { name: 'Сохранить ответ' }).click()
  expect(state.writes[1]).toEqual({ met: true, rating: 2, comment: 'Тестовый отзыв', review_notice_version: 'meeting-review-notice-v2' })
})

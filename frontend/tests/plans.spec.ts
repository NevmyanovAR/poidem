import { expect, test, type Page } from '@playwright/test'
import type { CheckedPlace } from '../src/types'

// Изолированный контракт UI. Все API-ответы здесь синтетические, в PostgreSQL
// не пишутся; серверные права/квоты проверяются pytest на отдельной БД.
const actor = '00000000-0000-4000-8000-000000000101'
const other = '00000000-0000-4000-8000-000000000202'
const venue: CheckedPlace = { provider: 'local', provider_place_id: '00000000-0000-4000-8000-000000003201', name: 'Общественное тестовое кафе', address: 'Тестовый город, улица Примерная, дом 1', latitude: null, longitude: null, status: 'approved', category: 'cafe', category_label: 'Кафе и кофейня', checked_at: new Date().toISOString(), policy_version: 'local-catalog-v1' }
const manyPlaces = Array.from({ length: 10 }, (_, index) => ({ ...venue, name: `Общественное кафе ${index + 1}`, provider_place_id: `00000000-0000-4000-8000-${String(index + 3201).padStart(12, '0')}` }))
const selectionId = '00000000-0000-4000-8000-000000003001'
const tomorrow = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10)
const categoryCases = [
  { label: 'Искусство', code: 'art', image: '/images/categories/art.webp' },
  { label: 'Кофе и еда', code: 'food', image: '/images/categories/food.webp' },
  { label: 'Прогулки', code: 'walks', image: '/images/categories/walks.webp', rendered: '/images/plan-covers/walks-cropped-v2.webp' },
  { label: 'Впечатления', code: 'experiences', image: '/images/categories/experiences.webp', rendered: '/images/categories/experiences-evening-v2.webp' },
  { label: 'Спорт', code: 'sport', image: '/images/categories/sport.webp' },
]
const initialPlan = (own = true) => ({
  id: own ? '00000000-0000-4000-8000-000000001001' : '00000000-0000-4000-8000-000000002001',
  author: { id: own ? actor : other, name: own ? 'Синтетический автор' : 'Синтетический участник' },
  title: own ? 'Собственный план' : 'План другого участника', category_code: 'art',
  description: 'Данные только браузерного теста', starts_at: `${tomorrow}T15:00:00Z`,
  venue: null as CheckedPlace | null, selected_place_id: null as string | null, place_status: 'legacy',
  time_zone: 'Europe/Moscow', place: 'Музей', publication_status: 'published', moderation_status: 'not_submitted',
  created_at: new Date().toISOString(), version: 1, image: '/images/gallery.jpeg', own, allowed_actions: own ? ['edit', 'cancel'] : [],
})
type TestPlan = ReturnType<typeof initialPlan>

async function api(page: Page, options: { own?: TestPlan[]; catalog?: TestPlan[]; used?: number; unavailable?: boolean; rejectContent?: boolean; placesUnavailable?: boolean } = {}) {
  const state = { own: options.own ?? [], catalog: options.catalog ?? [], used: options.used ?? 0, creations: 0, searches: [] as string[], resolutions: [] as unknown[], keys: [] as string[], unavailable: options.unavailable ?? false }
  await page.route('https://telegram.org/js/telegram-web-app.js', route => route.abort())
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname, method = request.method()
    const json = (value: unknown, status = 200) => route.fulfill({ status, json: value })
    const error = (message: string, status: number) => json({ error: { code: 'TEST_ERROR', message } }, status)
    if (path === '/api/v1/auth/telegram') return json({
      user: { id: actor, account_status: 'active' }, authorization: { method: 'telegram_init_data', verified_at: new Date().toISOString() }, csrf_token: 'synthetic-only',
      profile: { user_id: actor, name: 'Синтетический автор', age: 24, gender_code: 'woman', preference_code: 'any', bio: 'Тест', photo: { id: actor, url: '/images/gallery.jpeg' }, interest_ids: ['art', 'coffee', 'walks'], version: 1, moderation_status: 'not_submitted' },
    })
    if (path === '/api/v1/auth/csrf') return json({ user_id: actor, csrf_token: 'synthetic-only' })
    expect(request.headers()['x-account-context']).toBe(actor)
    if (state.unavailable) return error('Планы временно недоступны', 503)
    if (path.startsWith('/api/v1/places/')) {
      if (options.placesUnavailable) return error('Поиск мест пока не настроен. Можно сохранить черновик', 503)
      if (path.endsWith('/search')) { const q = new URL(request.url()).searchParams.get('q')!; state.searches.push(q); return json({ items: q.includes('Неизвест') ? [] : q.startsWith('Много') ? manyPlaces : [venue], attribution: '' }) }
      state.resolutions.push(request.postDataJSON())
      return json({ selection_id: selectionId, place: manyPlaces.find(item => item.provider_place_id === request.postDataJSON().provider_place_id && item.provider_place_id !== venue.provider_place_id) ?? venue })
    }
    if (path === '/api/v1/me/quotas') return json({ maximum: 3, used: state.used, remaining: 3 - state.used, day: tomorrow, time_zone: 'Europe/Moscow' })
    if (path === '/api/v1/me/activity') {
      const archived = new URL(request.url()).searchParams.get('scope') === 'archive'
      return json({ items: state.own.filter(item => (item.publication_status === 'cancelled') === archived).map(plan => ({ key: `plan:${plan.id}`, kind: 'plan', plan_id: plan.id, archived, hidden: false, plan: { ...plan, archived }, response: null, match: null })), next_cursor: null })
    }
    if (path === '/api/v1/me/plans') return json({ items: state.own, next_cursor: null })
    if (path === '/api/v1/me/responses' || path === '/api/v1/me/matches') return json({ items: [], next_cursor: null })
    if (path === '/api/v1/plans' && method === 'GET') return json({ items: state.catalog, next_cursor: null })
    const selected = [...state.own, ...state.catalog].find(item => path.startsWith(`/api/v1/plans/${item.id}`))
    if (selected && path.endsWith('/view') && method === 'POST') return json({ recorded: !selected.own })
    if (selected && path.endsWith('/author')) return json({ profile: { name: selected.author.name, age: 24, bio: 'Анкета только браузерного теста', interests: ['Искусство', 'Кофе', 'Прогулки'], photo: { url: '/images/gallery.jpeg' } } })
    if (selected && path.endsWith('/capacity')) return json({ count: 0, maximum: 15, remaining: 15, can_respond: !selected.own, own_response_id: null })
    if (selected && method === 'GET') return json({ plan: selected })
    if (path === '/api/v1/plans' && method === 'POST') {
      if (options.rejectContent) return json({ error: {
        code: 'PLAN_CONTENT_REJECTED', message: 'В планах нельзя предлагать наркотики, их покупку или употребление',
        fields: { description: 'В планах нельзя предлагать наркотики, их покупку или употребление' },
      } }, 422)
      if (state.used >= 3) return error('Дневной лимит достигнут', 429)
      const fields = request.postDataJSON()
      state.keys.push(request.headers()['idempotency-key'])
      state.creations++; state.used++
      const plan = { ...initialPlan(), ...fields, image: categoryCases.find(item => item.code === fields.category_code)?.image ?? '/fallback.svg', id: crypto.randomUUID(), publication_status: 'draft', venue: fields.selected_place_id ? venue : null, selected_place_id: fields.selected_place_id ?? null, place_status: fields.selected_place_id ? 'catalogue' : 'unselected', allowed_actions: ['edit', 'cancel', 'publish'] }
      state.own.unshift(plan)
      return json({ plan }, 201)
    }
    const plan = state.own.find(item => path.startsWith(`/api/v1/plans/${item.id}`))
    if (plan && method === 'PATCH') {
      const fields = request.postDataJSON()
      if (fields.expected_version !== plan.version) return error('План уже изменился', 409)
      Object.assign(plan, fields, { version: plan.version + 1 })
      return json({ plan })
    }
    if (plan && method === 'POST' && (path.endsWith('/publish') || path.endsWith('/cancel'))) {
      plan.publication_status = path.endsWith('/publish') ? 'published' : 'cancelled'
      plan.allowed_actions = plan.publication_status === 'cancelled' ? [] : ['edit', 'cancel']
      plan.version++
      return json({ plan })
    }
    return error('Неожиданный тестовый запрос', 404)
  })
  return state
}

async function launch(page: Page, path: string) {
  await page.goto(`${path}#tgWebAppData=synthetic-browser-contract`, { waitUntil: 'domcontentloaded' })
}

async function fillPlan(page: Page) {
  await page.getByRole('textbox', { name: 'Название плана' }).fill('Серверный план проверки')
  await page.getByRole('textbox', { name: 'Название места', exact: true }).fill('Вход в музей')
  await page.getByRole('textbox', { name: 'Адрес', exact: true }).fill('Тестовый город, улица 1')
  await page.locator('input[name=date]').fill(tomorrow)
  await page.locator('input[name=time]').fill('18:30')
  await page.getByRole('button', { name: 'Посмотреть план', exact: true }).click()
}

for (const category of categoryCases) {
  test(`category ${category.code} keeps its code and supplied cover through creation and publication`, async ({ page }) => {
    const state = await api(page)
    await launch(page, '/create')
    await expect(page.locator('select[name=category] option')).toHaveText(categoryCases.map(item => item.label))
    await page.locator('select[name=category]').selectOption({ label: category.label })
    const image = page.locator('.create-mood-image')
    await expect(image).toHaveAttribute('src', category.rendered ?? category.image)
    const asset = await page.request.get(category.rendered ?? category.image)
    expect(asset.ok()).toBe(true)
    expect(asset.headers()['content-type']).toContain('image/webp')
    await fillPlan(page)
    await page.getByRole('button', { name: 'Сохранить план', exact: true }).click()
    await expect(page).toHaveURL(/\/plans/)
    await expect(page.locator('.record-draft')).toBeVisible()
    await page.evaluate(() => document.fonts.ready)
    expect(state.own[0].category_code).toBe(category.code)
    await page.getByRole('button', { name: 'Опубликовать', exact: true }).click()
    await expect(page.locator('.record-own img').first()).toHaveAttribute('src', category.rendered ?? category.image)
    expect(state.own[0].publication_status).toBe('published')
  })
}

test('all five category filters show the matching real API cover without mobile overflow', async ({ page }, info) => {
  test.setTimeout(120000)
  const catalog = categoryCases.map((item, index) => ({ ...initialPlan(false), id: `00000000-0000-4000-8000-${String(index+1).padStart(12, '0')}`, title: `Категория ${item.label}`, category_code: item.code, image: item.image }))
  await api(page, { catalog })
  await launch(page, '/catalog')
  for (const width of [320,360,390,430,1366,1920]) {
    await page.setViewportSize({ width, height: 900 })
    for (const category of categoryCases) {
      await page.getByRole('button', { name: category.label, exact: true }).click()
      await expect(page.locator('.plan-card')).toHaveCount(1)
      const image = page.locator('.plan-card img').first()
      await expect(image).toHaveAttribute('src', category.rendered ?? category.image)
      await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
      expect(await page.evaluate(() => document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1)
    }
    await page.getByRole('button', { name: 'Все планы', exact: true }).click()
    await expect(page.locator('.plan-card')).toHaveCount(5)
    if (width === 390) await page.screenshot({ path: info.outputPath('five-categories-390.png'), fullPage: true })
  }
})

test('server content rejection shows its reason, keeps the form and spends no quota', async ({ page }) => {
  const state = await api(page, { rejectContent: true })
  await launch(page, '/create')
  await expect(page.getByText('3 из 3', { exact: true })).toBeVisible()
  await fillPlan(page)
  await page.getByRole('button', { name: 'Сохранить план', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('В планах нельзя предлагать наркотики')
  await expect(page).toHaveURL(url => url.pathname === '/create')
  expect(state.creations).toBe(0)
  expect(state.used).toBe(0)
  await page.getByRole('button', { name: 'Изменить', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Название плана' })).toHaveValue('Серверный план проверки')
})

test('create, restore, publish, edit and cancel use the server without localStorage', async ({ page }) => {
  const state = await api(page)
  await launch(page, '/create')
  await expect(page.getByText('3 из 3', { exact: true })).toBeVisible()
  await fillPlan(page)
  await page.getByRole('button', { name: 'Сохранить план', exact: true }).click()
  await expect(page).toHaveURL('/plans')
  await expect(page.getByText('Черновик', { exact: true })).toBeVisible()
  await launch(page, '/plans')
  await expect(page.getByRole('heading', { name: 'Серверный план проверки' })).toBeVisible()
  expect(state.creations).toBe(1)
  expect(state.keys[0]).toMatch(/^[\da-f-]{36}$/)
  await page.getByRole('button', { name: 'Опубликовать', exact: true }).click()
  await expect(page.getByText('Опубликован', { exact: true })).toBeVisible()
  await page.getByLabel('Действия со своим планом').click()
  await page.getByRole('link', { name: 'Изменить', exact: true }).click()
  await page.getByRole('textbox', { name: 'Название плана' }).fill('Изменённый серверный план')
  await page.getByRole('button', { name: 'Посмотреть план', exact: true }).click()
  await page.getByRole('button', { name: 'Сохранить изменения', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Изменённый серверный план' })).toBeVisible()
  expect(state.creations).toBe(1)
  await page.getByLabel('Действия со своим планом').click()
  await page.getByRole('button', { name: 'Отменить план', exact: true }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Отменить план', exact: true }).click()
  await page.getByRole('button', { name: 'Архив', exact: true }).click()
  await expect(page.getByText('Архив · Отменён', { exact: true })).toBeVisible()
  expect(state.used).toBe(1)
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('Изменённый серверный план')
})

test('catalogue shows only server offers, excludes the owner and has working detail navigation', async ({ page }) => {
  await api(page, { own: [initialPlan()], catalog: [initialPlan(), initialPlan(false)] })
  await page.addInitScript(() => localStorage.setItem('poidem:demo-mode:v1', 'true'))
  await launch(page, '/catalog')
  await expect(page.locator('.plan-card')).toHaveCount(1)
  await expect(page.getByRole('heading', { name: 'План другого участника' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Собственный план' })).toHaveCount(0)
  await expect(page.getByRole('switch')).toHaveCount(0)
  await page.locator('.plan-card').getByRole('link', { name: 'Пойдём?', exact: false }).click()
  await expect(page.getByRole('heading', { name: /Синтетический участник/ })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Пойдём?', exact: true })).toBeEnabled()
  await expect(page.getByRole('link', { name: 'Все планы', exact: true })).toBeVisible()
})

test('server quota blocks the fourth creation but does not block editing', async ({ page }) => {
  const own = initialPlan()
  await api(page, { own: [own], used: 3 })
  await launch(page, '/create')
  await expect(page.getByText('0 из 3', { exact: true })).toBeVisible()
  await fillPlan(page)
  await expect(page.getByRole('button', { name: 'Сохранить план', exact: true })).toBeDisabled()
  await launch(page, `/create?edit=${own.id}`)
  await page.getByRole('button', { name: 'Посмотреть план', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Сохранить изменения', exact: true })).toBeEnabled()
})

test('an unavailable API is shown as an error without fictional plans or a local quota fallback', async ({ page }) => {
  const state = await api(page, { unavailable: true })
  await launch(page, '/catalog')
  await expect(page.getByRole('alert')).toContainText('Планы временно недоступны')
  await expect(page.locator('.plan-card')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Пока нет опубликованных планов' })).toHaveCount(0)
  await launch(page, '/create')
  await expect(page.getByRole('button', { name: 'Повторить загрузку лимита', exact: true })).toBeVisible()
  await fillPlan(page)
  await expect(page.getByRole('button', { name: 'Сохранить план', exact: true })).toBeDisabled()
  state.unavailable = false
  await page.getByRole('button', { name: 'Повторить загрузку лимита', exact: true }).click()
  await expect(page.getByText('3 из 3', { exact: true })).toBeVisible()
  await expect(page.locator('.plan-review h3')).toHaveText('Серверный план проверки')
  await expect(page.getByRole('button', { name: 'Сохранить план', exact: true })).toBeEnabled()
})

test('server plan cards and actions fit mobile and desktop widths', async ({ page }) => {
  test.setTimeout(90000)
  const longText = { title: 'Достопримечательности'.repeat(4).slice(0, 80), place: 'Адрес'.repeat(32) }
  await api(page, { own: [{ ...initialPlan(), ...longText }], catalog: [{ ...initialPlan(false), ...longText }] })
  for (const width of [320, 360, 375, 390, 430, 1366, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    for (const path of ['/plans', '/catalog']) {
      await launch(page, path)
      await expect(page.locator(path === '/plans' ? '.my-plan' : '.plan-card')).toHaveCount(1)
      await page.evaluate(() => document.fonts.ready)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
      expect(overflow, `${path} at ${width}`).toBeLessThanOrEqual(1)
    }
    if (width === 320 || width === 1366) await page.screenshot({ path: test.info().outputPath(`plans-catalog-${width}.png`), fullPage: true })
  }
})



test('free fields save and publish even if legacy catalogue is unavailable', async ({ page }) => {
  const state = await api(page, { placesUnavailable: true })
  await launch(page, '/create')
  await fillPlan(page)
  await page.getByRole('button', { name: 'Сохранить план', exact: true }).click()
  await expect(page).toHaveURL('/plans', { timeout: 15000 })
  await expect(page.locator('.record-draft')).toBeVisible({ timeout: 15000 })
  await page.evaluate(() => document.fonts.ready)
  const publish = page.getByRole('button', { name: 'Опубликовать', exact: true })
  await expect(publish).toBeEnabled()
  await publish.click()
  await expect(page.getByText('Опубликован', { exact: true })).toBeVisible()
  expect(state.searches).toEqual([])
  expect(state.resolutions).toEqual([])
})

test('free place fields fit mobile and desktop without covering navigation', async ({ page, isMobile }) => {
  test.setTimeout(120000)
  await api(page)
  for (const width of isMobile ? [320,360,390,430] : [320,360,390,430,1366,1920]) {
    await page.setViewportSize({ width, height: 900 })
    await launch(page, '/create')
    await page.getByRole('textbox', { name: 'Название места', exact: true }).fill('Кафе с достаточно длинным названием')
    await page.getByRole('textbox', { name: 'Адрес', exact: true }).fill('Тестовый город, Примерная улица, 1. Корпус А')
    await page.locator('.meeting-place-fields').scrollIntoViewIfNeeded()
    expect(await page.evaluate(() => document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1)
    await page.screenshot({ path: test.info().outputPath(`free-place-${width}.png`) })
    await page.getByRole('link', { name: 'Мои планы', exact: true }).click()
    await expect(page).toHaveURL('/plans')
  }
})

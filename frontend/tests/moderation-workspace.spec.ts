import { expect, test, type Page } from '@playwright/test'
import { author, responder, planId, matchId, scenario, launch } from './connectionScenario'

// Synthetic objects only. Server permission/media revocation tests use PostgreSQL in pytest.
const at = '2026-12-01T10:00:00Z'
const ids = { report: '00000000-0000-4000-8000-000000008001', photo: '00000000-0000-4000-8000-000000008002', erasure: '00000000-0000-4000-8000-000000008003', review: '00000000-0000-4000-8000-000000008004' }
async function setup(page: Page, role = 'owner') {
  await scenario().install(page, responder)
  const rows = [
    { kind: 'reports', id: ids.report, title: 'danger', state: 'pending', urgent: true },
    { kind: 'photos', id: ids.photo, title: 'Автор фото', state: 'pending', urgent: false },
    { kind: 'places', id: planId, title: 'Название связанного плана', state: 'pending', urgent: false },
    { kind: 'reviews', id: `${ids.review}:author`, title: 'Встреча в галерее', state: 'attention', urgent: false },
    { kind: 'erasures', id: ids.erasure, title: 'Автор заявки', state: 'reviewing', urgent: false },
  ].map(row => ({ ...row, created_at: at, waiting_minutes: 120, actionable: true }))
  const report = { id: ids.report, target_type: 'plan', reason_code: 'danger', state: 'pending', created_at: at, comment: 'Синтетическое обращение', evidence: { title: 'Название при подаче жалобы', place: 'Старый адрес' }, current: { subject: { name: 'Автор плана', age: 24, bio: 'Текущее описание '.repeat(80), interests: ['Кино'], version: 3, photo_url: `/api/v1/admin/reports/${ids.report}/current-photo/${ids.photo}` }, plan: { id: planId, title: 'План сейчас', description: 'Подробности', place: 'Новый адрес', starts_at: at, version: 2 } }, can_hide_plan: true, decisions: [] as unknown[] }
  const photo = { id: ids.photo, state: 'pending', version: 2, user_name: 'Автор фото', created_at: at, submitted_at: at, expires_at: '2099-12-01T00:00:00Z', instruction: 'Покажи открытую ладонь', consent_version: 'test', can_decide: true, primary_url: '/images/gallery.jpeg', selfie_url: '/images/gallery.jpeg' }
  const place = { id: planId, plan_id: planId, plan_title: 'Название связанного плана', author_name: 'Автор плана', name: 'Название места', address: 'Тестовый адрес '.repeat(12), status: 'pending', revision: 1, version: 1, publication_status: 'published' }
  const review = { survey_id: ids.review, side: 'author', match_id: matchId, plan_id: planId, plan_title: 'Встреча в галерее', author: { id: author, name: 'Автор отзыва' }, subject: { id: responder, name: 'Участник встречи' }, rating: 4, comment: 'Тестовый отзыв', submitted_at: at, updated_at: at, meeting_starts_at: at, time_zone: 'Europe/Moscow', place: 'Галерея', meeting_cancelled: false, result: { result: 'mutual_yes', author_answered: true, responder_answered: true }, attention: true, note: '', version: 1, consent_version: 'meeting-review-notice-v2', consented_at: at, reports: [], report_decisions: [], meeting_events: [], notes: [] }
  const erasure = { id: ids.erasure, user_id: author, name: 'Автор заявки', state: 'reviewing', state_label: 'На рассмотрении', version: 2, created_at: at, future_meetings: 1, owner_protected: false, related_records: [{ kind: 'messages', count: 2 }], preview: { delete: ['Данные анкеты'], retain: ['Ограниченная история'] }, retained_profile_available: false, history: [{ state: 'requested', at, actor_id: author, reason: null }] }
  const state = { rows, queries: [] as string[], decisions: [] as string[], failPhoto: false, unavailable: false, holdDecision: null as Promise<void> | null }
  await page.route('**/api/v1/admin/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname.replace('/api/v1/admin/', '')
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === 'session') return role === 'user' ? json({ error: { code: 'FORBIDDEN', message: 'Доступ ограничен' } }, 403) : json({ role, permissions: role === 'analyst' ? ['analytics'] : role === 'moderator' ? ['moderation'] : ['users', 'plans', 'moderation', 'analytics', 'team', 'system', 'editorial'] })
    if (path === 'moderation/queue') {
      state.queries.push(url.search)
      const filter = url.searchParams.get('kind'), status = url.searchParams.get('state'), offset = Number(url.searchParams.get('cursor') || 0)
      const eligible = rows.filter(row => status === 'all' || (status === 'history' ? !row.actionable : status === 'actionable' ? row.actionable : row.state === status))
      const found = eligible.filter(row => filter === 'all' || row.kind === filter)
      const counts = Object.fromEntries(['reports','photos','places','reviews','erasures','cases'].map(kind => [kind, eligible.filter(row => row.kind === kind).length]))
      return json({ items: found.slice(offset, offset + 3), total: found.length, counts, next_cursor: offset + 3 < found.length ? String(offset + 3) : null, server_time: at })
    }
    if (path === 'places') return json({ items: [], total: 0, next_offset: null })
    if (path === `reports/${ids.report}`) return json(report)
    if (path.includes('/current-photo/')) return state.failPhoto ? json({}, 404) : route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#B8E4FF"/></svg>' })
    if (path === `reports/${ids.report}/decision`) { state.decisions.push('report'); rows[0].actionable = false; rows[0].state = 'reviewed'; report.state = 'reviewed'; report.decisions.push({ action: 'dismiss', reason: request.postDataJSON().reason, actor: 'owner', actor_id: responder, decided_at: at }); return json(report) }
    if (path === `photo-verifications/${ids.photo}/decision`) { state.decisions.push('photo'); rows[1].actionable = false; photo.can_decide = false; photo.state = 'approved'; return json(photo) }
    if (path === `photo-verifications/${ids.photo}`) return json(photo)
    if (path === 'place-checks') return json({ items: state.unavailable ? [] : [place], total: 1, next_offset: null })
    if (path.endsWith('/decision') && path.startsWith('place-checks/')) { state.decisions.push('place'); rows[2].actionable = false; place.status = 'confirmed'; return json(place) }
    if (path === `meeting-reviews/${ids.review}/author`) return json(review)
    if (path === 'meeting-reviews') { state.queries.push(url.search); return json({ items: [review], total: 1, next_offset: null }) }
    if (path.endsWith('/note')) { state.decisions.push('review'); rows[3].actionable = false; Object.assign(review, request.postDataJSON()); return json(review) }
    if (path === `erasure-requests/${ids.erasure}`) return json(erasure)
    if (path === `erasure-requests/${ids.erasure}/action`) { if (state.holdDecision) await state.holdDecision; state.decisions.push('erasure'); rows[4].actionable = false; Object.assign(erasure, { state: 'clarification', state_label: 'Требуется уточнение', version: 3 }); return json(erasure) }
    return route.fallback()
  })
  return state
}

test('one queue, full pagination, reason presets and Next preserve loaded rows and filters', async ({ page }) => {
  const state = await setup(page)
  await launch(page, '/admin?section=moderation')
  const list = page.getByLabel('Общая очередь модерации')
  await expect(list.locator('article')).toHaveCount(3)
  await page.getByRole('button', { name: 'Показать ещё задачи' }).click()
  await expect(list.locator('article')).toHaveCount(5)
  const trigger = list.getByRole('button', { name: 'Открыть задачу' }).first()
  await trigger.click()
  const drawer = page.locator('dialog.admin-drawer')
  await expect(drawer.getByText('Сведения на момент жалобы')).toBeVisible()
  await expect(drawer.getByText('Фото на момент жалобы не сохранено.', { exact: false })).toHaveCount(1)
  await drawer.getByRole('combobox', { name: 'Причина решения', exact: true }).selectOption({ label: 'Нарушение не подтверждено' })
  await drawer.getByRole('button', { name: 'Жалоба необоснованна' }).click()
  await expect(drawer.getByRole('button', { name: 'Следующая задача' })).toBeVisible()
  await drawer.getByRole('button', { name: 'Следующая задача' }).click()
  await expect(drawer.getByText('Автор фото', { exact: true })).toBeVisible()
  await expect(page.locator('dialog.admin-drawer')).toHaveCount(1)
  await expect(list.locator('article')).toHaveCount(5)
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await expect(list.locator('article')).toHaveCount(4)
  await expect(page.getByLabel('Тип задачи')).toHaveValue('all')
  expect(state.decisions).toEqual(['report'])
})

test('legacy links immediately open all five task types; actions stay in mobile and desktop viewport', async ({ page }, info) => {
  test.setTimeout(180000)
  await setup(page)
  const links = [
    [`/admin?section=moderation&report=${ids.report}`, 'Жалоба необоснованна', 'Автор плана, 24'],
    [`/admin?section=moderation&tab=photos&photo=${ids.photo}`, 'Подтвердить фото', 'Автор фото'],
    [`/admin?section=places&place=${planId}`, 'Подтвердить место', 'Название места'],
    [`/admin?section=moderation&tab=reviews&review=${ids.review}&side=author`, 'Сохранить пометку', 'Тестовый отзыв'],
    [`/admin?section=erasure&request=${ids.erasure}`, 'Удалить аккаунт', 'Автор заявки'],
  ]
  for (const width of [320,360,375,1366,1920]) {
    await page.setViewportSize({ width, height: width > 1000 ? 900 : 800 })
    for (const [link, action, text] of links) {
      await launch(page, link)
      const drawer = page.locator('dialog.admin-drawer')
      await expect(drawer.getByText(text, { exact: true }).first()).toBeVisible()
      await expect(drawer.getByRole('button', { name: action, exact: true })).toBeInViewport()
      expect(await drawer.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1)
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
      if ([375,1366].includes(width)) await page.screenshot({ path: info.outputPath(`${width}-${new URL(link, 'http://local').searchParams.toString().replace(/[^a-z0-9]/gi, '_')}.png`) })
      await page.keyboard.press('Escape')
      await expect(drawer).toHaveCount(0)
    }
  }
})

test('photo viewer, nested deletion confirmation and denied context retain existing safeguards', async ({ page }) => {
  const state = await setup(page, 'moderator')
  await launch(page, `/admin?section=moderation&report=${ids.report}`)
  const drawer = page.locator('dialog.admin-drawer')
  const current = drawer.getByLabel('Текущие сведения')
  await expect(drawer).toHaveAttribute('aria-busy', 'false')
  await current.locator('button').first().click()
  await expect(page.locator('dialog.photo-lightbox')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('dialog.photo-lightbox')).toHaveCount(0)
  await expect(current.locator('button').first()).toBeFocused()
  await expect(drawer).toBeVisible()
  await launch(page, `/admin?section=erasure&request=${ids.erasure}`)
  await expect(drawer).toHaveAttribute('aria-busy', 'false')
  await drawer.getByRole('button', { name: 'Удалить аккаунт', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Удалить аккаунт «Автор заявки»?' })).toBeVisible()
  expect(state.decisions).toHaveLength(0)
  await page.keyboard.press('Escape')
  await expect(page.locator('dialog.modal')).toHaveCount(0)
  await expect(drawer).toHaveAttribute('aria-busy', 'false')
  await expect(drawer).toBeVisible()
  await drawer.getByRole('button', { name: 'Запросить уточнение', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Запросить уточнение', exact: true })
  await expect(modal).toHaveJSProperty('open', true)
  await modal.getByLabel('Причина и необходимое действие').fill('Нужно уточнение заявки')
  await modal.getByRole('button', { name: 'Отправить', exact: true }).click()
  await expect(drawer.getByRole('button', { name: 'Следующая задача' })).toBeVisible()
  expect(state.decisions).toEqual(['erasure'])
})

test('a resolved task preserves list scroll, and short viewport keeps decisions accessible', async ({ page }) => {
  const state = await setup(page)
  state.rows.push(...Array.from({ length: 4 }, (_, index) => ({ ...state.rows[0], id: `extra-${index}` })))
  await page.setViewportSize({ width: 320, height: 640 })
  await launch(page, '/admin?section=moderation')
  await expect(page.getByLabel('Общая очередь модерации').locator('article')).toHaveCount(3)
  const cards = page.getByLabel('Общая очередь модерации').locator('article')
  while (await cards.count() < state.rows.length) {
    const loaded = await cards.count()
    await page.getByRole('button', { name: 'Показать ещё задачи' }).click()
    await expect(cards).toHaveCount(Math.min(state.rows.length, loaded + 3))
  }
  const list = page.getByLabel('Общая очередь модерации')
  const trigger = list.getByRole('button', { name: 'Открыть задачу' }).nth(4)
  await trigger.scrollIntoViewIfNeeded()
  const y = await page.evaluate(() => scrollY)
  await trigger.click()
  const drawer = page.locator('dialog.admin-drawer')
  await drawer.getByRole('button', { name: 'Запросить уточнение', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Запросить уточнение', exact: true })
  await modal.getByLabel('Причина и необходимое действие').fill('Нужно уточнить просьбу')
  await modal.getByRole('button', { name: 'Отправить', exact: true }).click()
  await expect(drawer.getByRole('button', { name: 'Следующая задача' })).toBeVisible()
  await expect(modal).toHaveCount(0)
  await expect(drawer).toHaveAttribute('aria-busy', 'false')
  await expect.poll(() => drawer.evaluate(node => ({ inside: node.contains(document.activeElement), activeTag: document.activeElement?.tagName }))).toMatchObject({ inside: true })
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await expect(list.locator('article')).toHaveCount(8)
  await expect.poll(async () => Math.abs(await page.evaluate(() => scrollY) - y)).toBeLessThanOrEqual(2)
  await expect(page.getByRole('combobox', { name: 'Состояние', exact: true })).toHaveValue('actionable')
  await list.getByRole('button', { name: 'Открыть задачу' }).nth(2).click()
  await page.setViewportSize({ width: 320, height: 360 })
  await drawer.getByRole('button', { name: 'Не удалось подтвердить', exact: true }).click()
  await drawer.getByLabel('Причина, почему место не подтверждено').fill('Синтетическое уточнение адреса')
  await expect(drawer.getByRole('button', { name: 'Не удалось подтвердить', exact: true })).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
})

test('resolved task stays protected during submission and closes after the nested modal finishes', async ({ page }) => {
  const state = await setup(page)
  let release!: () => void
  state.holdDecision = new Promise<void>(resolve => { release = resolve })
  await launch(page, `/admin?section=erasure&request=${ids.erasure}`)
  const drawer = page.locator('dialog.admin-drawer')
  await drawer.getByRole('button', { name: 'Запросить уточнение', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Запросить уточнение', exact: true })
  await modal.getByLabel('Причина и необходимое действие').fill('Синтетическое уточнение заявки')
  await modal.getByRole('button', { name: 'Отправить', exact: true }).click()
  try {
    await expect(drawer).toHaveAttribute('aria-busy', 'true')
    await page.keyboard.press('Escape')
    await expect(modal).toHaveJSProperty('open', true)
    await expect(drawer).toBeVisible()
    expect(state.decisions).toHaveLength(0)
  } finally { release() }
  await expect(modal).toHaveCount(0)
  await expect(drawer).toHaveAttribute('aria-busy', 'false')
  await expect.poll(() => drawer.evaluate(node => ({ inside: node.contains(document.activeElement), activeTag: document.activeElement?.tagName }))).toMatchObject({ inside: true })
  await expect(drawer.getByRole('button', { name: 'Следующая задача' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  expect(state.decisions).toEqual(['erasure'])
})

for (const role of ['analyst', 'user']) test(`${role} has no moderation workspace`, async ({ page }) => {
  const state = await setup(page, role)
  await launch(page, '/admin?section=moderation')
  if (role === 'analyst') {
    await expect(page.getByRole('navigation', { name: 'Разделы администратора' })).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Разделы администратора' }).getByRole('button', { name: 'Модерация', exact: true })).toHaveCount(0)
  }
  else await expect(page.getByRole('heading', { name: 'Доступ ограничен', exact: true })).toBeVisible()
  expect(state.queries).toHaveLength(0)
})

test('unavailable current photo stays a neutral placeholder and never becomes historical evidence', async ({ page }) => {
  const state = await setup(page, 'moderator'); state.failPhoto = true
  await launch(page, `/admin?section=moderation&report=${ids.report}`)
  const current = page.locator('dialog.admin-drawer').getByLabel('Текущие сведения')
  await current.scrollIntoViewIfNeeded()
  await expect(current.getByRole('img', { name: 'Фотография недоступна', exact: true })).toBeVisible()
  await expect(page.locator('dialog.admin-drawer').getByText('Фото на момент жалобы не сохранено.', { exact: false })).toHaveCount(1)
})

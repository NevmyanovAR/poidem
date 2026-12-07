import { moderationPage } from './helpers/moderationQueue'
import { expect, test, type Page } from '@playwright/test'
import { author, planId, responder, launch, scenario } from './connectionScenario'

// Only synthetic records and protected API contracts; no real users or media.
const title = 'Длинное название плана для проверки доступности подробностей и действий'
const photoId = '00000000-0000-4000-8000-000000009001'
const timestamp = '2026-11-26T12:00:00Z'

async function setup(page: Page) {
  await scenario().install(page, responder)
  const state = { failPhoto: false, failDecision: false, writes: [] as unknown[], photoGate: null as Promise<void> | null }
  const profile = { id: author, name: 'Синтетический участник', state: 'active', profile_state: 'approved', created_at: timestamp, plans: 2, matches: 1, related_reports: 1 }
  const plans = Array.from({ length: 25 }, (_, i) => ({ id: `${planId.slice(0, -2)}${String(i + 1).padStart(2, '0')}`, title: `${title} · ${i + 1}`, category: 'Искусство', category_code: 'art', starts_at: '2099-01-12T16:00:00Z', time_zone: 'Europe/Moscow', publication_status: 'published', moderation_status: 'not_submitted', responses: 3, created_at: timestamp, author: { id: author, name: profile.name }, description: 'Подробности без лишних переходов. '.repeat(120), place: 'Очень длинное название общественного места · Тестовый город, улица Примерная, дом 12, корпус 3', has_reports: true, related_reports: 1 }))
  const checks = Array.from({ length: 25 }, (_, i) => ({ id: `check-${i}`, plan_id: plans[i].id, plan_title: plans[i].title, author_name: profile.name, name: 'Общественное место', address: 'Тестовый город, Примерная улица, 12', legacy_place: '', status: 'pending', revision: 3, version: 7, reason: null, checked_at: null, publication_status: 'published' }))
  const photos = Array.from({ length: 25 }, (_, i) => ({ id: i ? `photo-${i}` : photoId, state: 'pending', version: 4, user_name: `${profile.name} · ${i + 1}`, created_at: timestamp, submitted_at: timestamp, expires_at: '2099-01-01T12:00:00Z', reviewed_at: null, instruction: 'Покажи открытую ладонь рядом с лицом', reason_code: null, reason: null, consent_version: 'synthetic-consent' }))
  const places = ['a', 'b'].map(id => ({ id, name: `Синтетический музей ${id}`, address: 'Примерная улица, 1', city: 'Тестовый город', category: 'museum', category_label: 'Музей', status: 'pending', version: 2, created_at: timestamp, updated_at: timestamp, reviewed_at: null, reason: null }))
  await page.route('**/api/v1/admin/**', async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname.replace('/api/v1/admin/', '')
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === 'moderation/queue') { const kind = url.searchParams.get('kind'); return json(kind === 'photos' ? moderationPage('photos', photos.map(p => ({ id:p.id, title:p.user_name, state:p.state }))) : kind === 'places' ? moderationPage('places', checks.map(p => ({ id:p.id, title:p.name, state:p.status }))) : moderationPage('reports', [])) }
    if (path === 'session') return json({ role: 'owner', permissions: ['analytics', 'users', 'plans', 'moderation', 'system', 'editorial', 'team'] })
    if (path === 'plans') return json({ items: plans, total: 25, next_cursor: null })
    if (path.startsWith('plans/')) return json(plans.find(p => p.id === path.slice(6)))
    if (path === 'users') return json({ items: [profile], total: 1, next_cursor: null })
    if (path.startsWith('users/')) return json(profile)
    if (path === 'audit') return json({ items: [], total: 0, next_offset: null })
    if (path === 'place-checks') return json({ items: url.searchParams.has('identity') ? checks.filter(p => p.id === url.searchParams.get('identity')) : checks, total: 25, next_offset: null })
    if (path.startsWith('place-checks/') && path.endsWith('/decision')) { state.writes.push(req.postDataJSON()); return json(checks[0]) }
    if (path === 'photo-verifications') return json({ items: photos, next_offset: null })
    if (path.startsWith('photo-verifications/') && path.includes('/photo/')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#550707"/><circle cx="150" cy="140" r="60" fill="#B8E4FF"/></svg>' })
    if (path.startsWith('photo-verifications/') && path.endsWith('/decision')) {
      state.writes.push(req.postDataJSON())
      return state.failDecision ? json({ error: { code: 'VERSION_CONFLICT', message: 'Заявка уже изменилась' } }, 409) : json(photos[0])
    }
    if (path.startsWith('photo-verifications/')) {
      if (state.photoGate) await state.photoGate
      if (state.failPhoto) return json({ error: { code: 'NOT_FOUND', message: 'Заявка недоступна' } }, 404)
      return json({ ...photos.find(p => p.id === path.slice('photo-verifications/'.length)), can_decide: true, primary_url: '/api/v1/admin/photo-verifications/test/photo/primary', selfie_url: '/api/v1/admin/photo-verifications/test/photo/selfie' })
    }
    if (path === 'places') return json({ items: places, total: 2, next_offset: null })
    if (path.startsWith('places/')) { const value = places.find(p => p.id === path.slice(7)); return json({ ...value, possible_duplicates: places.filter(p => p !== value) }) }
    if (path === 'reports') return json({ items: [], next_cursor: null })
    return route.fallback()
  })
  return state
}

async function visiblePanel(page: Page, width: number) {
  const panel = page.locator('dialog.admin-drawer')
  await expect(panel).toBeVisible()
  const box = (await panel.boundingBox())!
  expect(Math.abs(box.x - (width > 680 ? width - 620 : 0))).toBeLessThanOrEqual(1)
  expect(box.y).toBeGreaterThanOrEqual(0)
  expect(box.width).toBeLessThanOrEqual(width)
  expect(box.height).toBeLessThanOrEqual((await page.viewportSize())!.height)
  expect(await panel.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
  for (const selector of ['.admin-drawer-heading', '.admin-drawer-actions']) {
    const area = panel.locator(selector)
    if (!await area.count()) continue
    const rect = (await area.boundingBox())!
    expect(rect.y).toBeGreaterThanOrEqual(box.y)
    expect(rect.y + rect.height).toBeLessThanOrEqual(box.y + box.height + 1)
  }
  return panel
}

test('plans, place checks and photo requests immediately open a viewport panel at every target width', async ({ page }, info) => {
  test.setTimeout(180000)
  await setup(page)
  const mobile = info.project.name === 'iphone-webkit' || info.project.name === 'android-chrome'
  for (const width of mobile ? [320, 360, 390, 430] : [320, 360, 390, 430, 1366, 1920]) {
    await page.setViewportSize({ width, height: width > 1000 ? 900 : 844 })
    for (const kind of ['plans', 'places', 'photos']) {
      await launch(page, kind === 'photos' ? '/admin?section=moderation&tab=photos' : `/admin?section=${kind}`)
      const trigger = kind === 'plans' ? page.getByRole('button', { name: `Открыть ${title} · 25`, exact: true }) : page.getByRole('button', { name: 'Открыть задачу', exact: true }).last()
      await trigger.scrollIntoViewIfNeeded()
      const before = await page.evaluate(() => ({ y: scrollY, x: scrollX }))
      await trigger.click()
      const panel = await visiblePanel(page, width)
      expect(await page.evaluate(() => document.body.style.top)).toBe(`${-before.y}px`)
      await expect(panel.locator('h3').first()).toContainText(kind === 'photos' ? 'Синтетический участник · 25' : kind === 'places' ? 'Общественное место' : `${title} · 25`)
      if ([390, 1366, 1920].includes(width)) await page.screenshot({ path: info.outputPath(`${kind}-drawer-${width}.png`) })
      if (kind === 'plans') {
        await panel.locator('.admin-drawer-scroll').evaluate(node => { node.scrollTop = node.scrollHeight })
        expect(await panel.locator('.admin-drawer-scroll').evaluate(node => node.scrollTop)).toBeGreaterThan(100)
        await visiblePanel(page, width)
        if (width === 1366) await page.screenshot({ path: info.outputPath('plans-drawer-scrolled-1366.png') })
      }
      await panel.locator('.admin-drawer-close').click()
      await expect(panel).toHaveCount(0)
      await expect(trigger).toBeFocused()
      await expect.poll(async () => Math.abs(await page.evaluate(() => scrollY) - before.y)).toBeLessThanOrEqual(2)
    }
  }
})

test('Escape, browser Back, Telegram Back and keyboard preserve filters and table position', async ({ page }) => {
  await setup(page)
  await launch(page, '/admin?section=plans')
  await page.getByLabel('Поиск', { exact: true }).fill('галерея')
  await page.getByRole('button', { name: 'Найти', exact: true }).click()
  const table = page.locator('.admin-table-scroll').first()
  await table.evaluate(node => { node.scrollLeft = node.scrollWidth })
  const x = await table.evaluate(node => node.scrollLeft)
  const trigger = page.getByRole('button', { name: `Открыть ${title} · 1`, exact: true })
  const original = page.url()
  for (const method of ['escape', 'browser', 'telegram']) {
    await trigger.click()
    const panel = page.locator('dialog.admin-drawer')
    await expect(panel.locator('.admin-drawer-heading h2')).toBeFocused()
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press('Tab')
      expect(await panel.evaluate(node => node.contains(document.activeElement))).toBe(true)
    }
    for (let i = 0; i < 4; i++) {
      await page.keyboard.press('Shift+Tab')
      expect(await panel.evaluate(node => node.contains(document.activeElement))).toBe(true)
    }
    if (method === 'escape') await page.keyboard.press('Escape')
    else if (method === 'browser') await page.evaluate(() => history.back())
    else expect(await page.evaluate(() => window.dispatchEvent(new Event('poidem:overlay-back', { cancelable: true })))).toBe(false)
    await expect(panel).toHaveCount(0)
    await expect(trigger).toBeFocused()
    expect(page.url()).toBe(original)
    await expect(page.getByLabel('Поиск', { exact: true })).toHaveValue('галерея')
    expect(await table.evaluate(node => node.scrollLeft)).toBe(x)
  }
  await page.getByRole('button', { name: `Открыть ${title} · 2`, exact: true }).click()
  await expect(page.locator('.admin-object-detail h3')).toHaveText(`${title} · 2`)
  await page.getByRole('link', { name: 'Связанные жалобы · 1', exact: true }).click()
  await expect(page.locator('dialog.admin-drawer')).toHaveCount(0)
  await expect(page).toHaveURL(new RegExp(`section=moderation&plan=`))
  await page.goBack()
  await expect(page).toHaveURL(original)
  await expect(page.locator('dialog.admin-drawer')).toHaveCount(0)
})

test('photo drawer handles loading, late replies, errors, zoom and nested confirmations without losing context', async ({ page }) => {
  const state = await setup(page)
  await launch(page, '/admin?section=moderation')
  await page.getByRole('combobox', { name: 'Тип задачи' }).selectOption('photos')
  let release!: () => void
  state.photoGate = new Promise<void>(resolve => { release = resolve })
  const trigger = page.getByRole('button', { name: 'Открыть задачу', exact: true }).first()
  await trigger.click()
  await expect(page.locator('.admin-drawer [role=status]')).toHaveText('Загружаем заявку…')
  await page.keyboard.press('Escape')
  await expect(page.locator('.admin-drawer')).toHaveCount(0)
  release(); state.photoGate = null; state.failPhoto = true
  await trigger.click()
  await expect(page.locator('.admin-drawer [role=alert]')).toHaveText('Заявка недоступна')
  state.failPhoto = false
  await page.locator('.admin-drawer').getByRole('button', { name: 'Повторить', exact: true }).click()
  await expect(page.locator('.verification-compare')).toBeVisible()
  await page.getByRole('button', { name: 'Открыть фотографию Проверочное селфи', exact: true }).click()
  await expect(page.locator('.photo-lightbox')).toBeVisible()
  await page.evaluate(() => history.back())
  await expect(page.locator('.photo-lightbox')).toHaveCount(0)
  await expect(page.locator('.admin-drawer')).toBeVisible()
  await page.getByRole('button', { name: 'Подтвердить фото', exact: true }).click()
  await expect(page.locator('dialog.modal')).toBeVisible()
  await page.evaluate(() => history.back())
  await expect(page.locator('dialog.modal')).toHaveCount(0)
  await expect(page.locator('.admin-drawer')).toBeVisible()
  await page.getByRole('button', { name: 'Подтвердить фото', exact: true }).click()
  state.failDecision = true
  await page.locator('dialog.modal').getByRole('button', { name: 'Подтвердить фото', exact: true }).click()
  await expect(page.locator('dialog.modal [role=alert]')).toHaveText('Заявка уже изменилась')
  expect(state.writes).toHaveLength(1)
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await expect(page.locator('.admin-drawer')).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

test('place approval stays visible and requires one click in a reduced viewport', async ({ page }) => {
  const state = await setup(page)
  await launch(page, '/admin?section=places')
  await page.getByRole('button', { name: 'Открыть задачу', exact: true }).first().click()
  await expect(page.getByRole('button', { name: 'Подтвердить место', exact: true })).toBeEnabled()
  await page.setViewportSize({ width: 320, height: 400 })
  await visiblePanel(page, 320)
  await expect(page.getByRole('button', { name: 'Подтвердить место', exact: true })).toBeInViewport()
  await page.getByRole('button', { name: 'Подтвердить место', exact: true }).click()
  await expect(page.locator('dialog.modal')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Следующая задача' })).toBeVisible()
  expect(state.writes).toEqual([{ expected_revision: 3, expected_version: 7, decision: 'confirmed', reason: '', evidence_confirmed: true }])
})

test('catalogue duplicate switches within one panel and returns to the original list trigger', async ({ page }) => {
  await setup(page)
  await launch(page, '/admin?section=places')
  await page.getByText('Сохранённый каталог мест', { exact: true }).click()
  const trigger = page.getByRole('button', { name: 'Рассмотреть место', exact: true }).first()
  await trigger.click()
  await expect(page.getByLabel('Название места', { exact: true })).toHaveValue('Синтетический музей a')
  await page.getByRole('button', { name: 'Открыть совпадение', exact: true }).click()
  await expect(page.getByLabel('Название места', { exact: true })).toHaveValue('Синтетический музей b')
  await expect(page.locator('.admin-drawer')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(page.locator('.admin-drawer')).toHaveCount(0)
  await expect(trigger).toBeFocused()
  await expect(page.locator('details').filter({ has: page.getByText('Сохранённый каталог мест', { exact: true }) })).toHaveAttribute('open', '')
})

import { expect, test, type Page } from '@playwright/test'
import { CATEGORY_COVERS, resolvePlanCover } from '../src/data/catalogs'
import { author, responder, scenario, launch } from './connectionScenario'

const widths = [320, 360, 390, 430, 768, 1366, 1920]
const capture = (width: number) => [390, 1366, 1920].includes(width)
const targetWidths = (project: string) => ['iphone-webkit', 'android-chrome'].includes(project) ? widths.filter(width => width <= 430) : widths

test('category defaults resolve legacy assets and preserve custom photos', () => {
  expect(resolvePlanCover('/images/categories/experiences.webp')).toBe(CATEGORY_COVERS['Впечатления'])
  expect(resolvePlanCover('/images/categories/walks.webp')).toBe('/images/plan-covers/walks-cropped-v2.webp')
  for (const src of ['/api/v1/media/photos/private', '/images/editorial.jpg', CATEGORY_COVERS['Искусство'], CATEGORY_COVERS['Спорт'], CATEGORY_COVERS['Кофе и еда']]) expect(resolvePlanCover(src)).toBe(src)
  expect(CATEGORY_COVERS['Прогулки']).toBe('/images/categories/walks.webp')
})

test('published own plan cover fills its existing frame at every target width', async ({ page }, info) => {
  test.setTimeout(180000)
  await scenario({ image: '/images/categories/walks.webp', categoryCode: 'walks' }).install(page, author)
  for (const width of targetWidths(info.project.name)) {
    await page.setViewportSize({ width, height: width >= 768 ? 900 : 844 })
    await launch(page, '/plans?tab=own')
    const card = page.locator('[data-record-kind="own"]'), image = card.locator(':scope > img')
    await expect(card).toContainText('Опубликован')
    await expect(image).toHaveAttribute('src', '/images/plan-covers/walks-cropped-v2.webp')
    await image.evaluate(async node => { await (node as HTMLImageElement).decode() })
    expect(await image.evaluate(node => ({ width: (node as HTMLImageElement).naturalWidth, fit: getComputedStyle(node).objectFit }))).toEqual({ width: 1252, fit: 'cover' })
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
    await card.locator('summary').click()
    await expect(card.getByRole('link', { name: 'Изменить', exact: true })).toBeVisible()
    await card.locator('summary').click()
    if (capture(width)) await card.screenshot({ path: info.outputPath(`plan-after-${width}.png`) })
  }
})

test('new experiences asset works with old API cover and all category choices', async ({ page }) => {
  await scenario({ image: '/images/categories/experiences.webp', categoryCode: 'experiences' }).install(page, author)
  await launch(page, '/plans?tab=own')
  const image = page.locator('[data-record-kind="own"] > img')
  await expect(image).toHaveAttribute('src', CATEGORY_COVERS['Впечатления'])
  await image.evaluate(async node => { await (node as HTMLImageElement).decode() })
  expect(await image.evaluate(node => (node as HTMLImageElement).naturalWidth)).toBe(1254)
  await launch(page, '/catalog')
  for (const name of Object.keys(CATEGORY_COVERS)) await expect(page.getByRole('button', { name, exact: true })).toBeVisible()
  await launch(page, '/create')
  const category = page.locator('select[name=category]')
  await category.selectOption({ label: 'Впечатления' })
  await expect(page.locator('.create-mood-image')).toHaveAttribute('src', CATEGORY_COVERS['Впечатления'])
})

async function adminScenario(page: Page) {
  await scenario().install(page, author)
  const user = { id: responder, name: 'Синтетический участник', state: 'active', created_at: '2027-01-01T10:00:00Z', profile_state: 'not_submitted', plans: 0, matches: 0, photo_url: `/api/v1/admin/users/${responder}/photo/synthetic` }
  const missing = { ...user, id: author, name: 'Без фотографии', photo_url: null }
  const state = { fail: false }
  await page.route('**/api/v1/admin/**', async route => {
    const url = new URL(route.request().url()), path = url.pathname.replace('/api/v1/admin/', '')
    if (path === 'session') return route.fulfill({ json: { role: 'owner', permissions: ['users', 'moderation', 'team'] } })
    if (path === 'notification-settings') return route.fulfill({ json: { enabled: false, version: 1, bot_ready: false, bot_notifications_enabled: false } })
    if (path.includes('/photo/')) return state.fail ? route.fulfill({ status: 404 }) : route.fulfill({ contentType: 'image/svg+xml', headers: { 'Cache-Control': 'no-store' }, body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="420"><rect width="300" height="420" fill="#B8E4FF"/><circle cx="150" cy="125" r="60" fill="#550707"/></svg>' })
    if (path === 'users') return route.fulfill({ json: { items: url.searchParams.get('q') ? [user] : [user, missing], total: 2, next_cursor: null } })
    if (path.startsWith('users/')) return route.fulfill({ json: { ...user, related_reports: 0 } })
    if (path === 'audit') return route.fulfill({ json: { items: [], total: 0, next_offset: null } })
    return route.fallback()
  })
  return state
}

test('admin profile photo overlay preserves list, focus and nested details at all widths', async ({ page }, info) => {
  test.setTimeout(180000)
  await adminScenario(page)
  for (const width of targetWidths(info.project.name)) {
    await page.setViewportSize({ width, height: width >= 768 ? 900 : 844 })
    await launch(page, '/admin?section=users')
    await expect(page.locator('.admin-user-photo:disabled')).toHaveCount(1)
    const thumb = page.getByRole('button', { name: 'Открыть фотографию Синтетический участник', exact: true })
    await expect(thumb).toBeEnabled()
    if (capture(width)) await page.screenshot({ path: info.outputPath(`admin-after-${width}.png`) })
    await thumb.click()
    const lightbox = page.locator('dialog.photo-lightbox')
    await expect(lightbox).toBeVisible()
    const bounds = (await lightbox.boundingBox())!
    expect(bounds.width).toBeLessThanOrEqual(width)
    expect(await lightbox.locator('img').evaluate(node => getComputedStyle(node).objectFit)).toBe('contain')
    if (capture(width)) await page.screenshot({ path: info.outputPath(`admin-photo-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(lightbox).toHaveCount(0)
    await expect(thumb).toBeFocused()
    await page.getByRole('button', { name: 'Открыть Синтетический участник', exact: true }).click()
    const drawer = page.locator('dialog.admin-drawer')
    await drawer.locator('.admin-user-photo').click()
    await expect(lightbox).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(lightbox).toHaveCount(0)
    await expect(drawer).toBeVisible()
    await drawer.getByRole('button', { name: 'Закрыть подробности' }).click()
    await expect(drawer).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1)
  }
})

test('admin unavailable photo is a neutral placeholder and filters survive photo Back', async ({ page }) => {
  const state = await adminScenario(page)
  await launch(page, '/admin?section=users')
  await page.getByPlaceholder('Имя или полный UUID').fill('Синтетический')
  await page.getByRole('button', { name: 'Найти', exact: true }).click()
  const thumb = page.getByRole('button', { name: 'Открыть фотографию Синтетический участник', exact: true })
  await thumb.click()
  await page.goBack()
  await expect(page.locator('dialog.photo-lightbox')).toHaveCount(0)
  await expect(page.getByPlaceholder('Имя или полный UUID')).toHaveValue('Синтетический')
  state.fail = true
  await page.reload()
  await expect(page.locator('.admin-user-photo:disabled')).toHaveCount(2)
})

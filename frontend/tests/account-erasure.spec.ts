import { moderationPage } from './helpers/moderationQueue'
import { expect, test, type Page } from '@playwright/test'
import { author, responder, matchId, launch, scenario } from './connectionScenario'
import { erasureLabels, type ErasureDetail, type ErasureState } from '../src/api/erasure'

const id = '00000000-0000-4000-8000-000000008101'
async function setup(page: Page, staff = false, selfDelete = false) {
  await scenario().install(page, staff && !selfDelete ? responder : author)
  const initial: ErasureDetail = { id, user_id: author, name: 'Синтетическая анкета', state: 'requested', state_label: erasureLabels.requested, version: 1, created_at: '2026-11-28T12:00:00Z', updated_at: '2026-11-28T12:00:00Z', completed_at: null, hold_expires_at: null, can_withdraw: true, receipt_token: 'synthetic-only-capability', contact_route: 'settings', reason: null, erased: false, future_meetings: 1, owner_protected: false, retained_profile_available: false, related_records: [{ kind: 'messages', count: 4 }], history: [], preview: { delete: ['Анкета, личные фотографии и сессии'], retain: ['Обезличенная история и сообщения другого участника', 'Закрытая карточка анкеты на 14 дней'] } }
  const state = { row: null as ErasureDetail | null, writes: [] as Record<string, unknown>[], directDeletes: 0, fail: false }
  function transition(next: ErasureState, reason: string | null = null) { state.row = { ...(state.row ?? initial), state: next, state_label: erasureLabels[next], version: (state.row?.version ?? 0)+1, can_withdraw: !['processing','completed','withdrawn'].includes(next), reason } }
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!staff) return route.fulfill({ status: 403, json: { error: { code: 'ADMIN_REQUIRED', message: 'Доступ ограничен' } } })
    if (path === '/api/v1/admin/moderation/queue') return route.fulfill({ json: moderationPage('erasures', state.row ? [{ id: state.row.id, title:state.row.name, state: state.row.state }] : []) })
    if (path.endsWith('/session')) return route.fulfill({ json: { role: 'moderator', permissions: ['moderation'] } })
    if (path.endsWith('/retained-profile')) return route.fulfill({ json: { name: initial.name, label: 'Аккаунт удалён', expires_at: '2099-01-01T12:00:00Z', photo_url: null, profile: { name: initial.name, age: 25, bio: 'Только синтетические данные', interest_ids: [] } } })
    if (path.endsWith('/action')) {
      const body = route.request().postDataJSON(); state.writes.push(body)
      transition(body.action === 'review' ? 'reviewing' : body.action === 'execute' ? 'completed' : body.action === 'clarify' ? 'clarification' : 'escalated', body.reason ?? null)
      if (body.action === 'execute') state.row = { ...state.row!, erased: true, retained_profile_available: true }
      if (selfDelete && body.action === 'execute') return route.fulfill({ json: {
        id, state: 'completed', state_label: erasureLabels.completed, version: state.row!.version,
        created_at: initial.created_at, updated_at: initial.updated_at, completed_at: initial.updated_at,
        hold_expires_at: null, can_withdraw: false, receipt_token: null, contact_route: 'settings', reason: null,
      } })
      return route.fulfill({ json: state.row })
    }
    if (path.endsWith('/erasure-requests')) return route.fulfill({ json: { items: state.row ? [state.row] : [], next_offset: null } })
    if (path.endsWith('/'+id)) return route.fulfill({ json: state.row })
    return route.fallback()
  })
  await page.route('**/api/v1/me', route => { if (route.request().method() === 'DELETE') state.directDeletes++; return route.fallback() })
  await page.route('**/api/v1/me/deletion-request**', route => {
    if (state.fail) return route.fulfill({ status: 503, json: { error: { code: 'TEMPORARY', message: 'Не удалось отправить заявку' } } })
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON(); state.writes.push(body)
      expect(route.request().headers()['x-csrf-token']).toBe('synthetic-only')
      if (new URL(route.request().url()).pathname.endsWith('/action')) transition(body.action === 'withdraw' ? 'withdrawn' : 'requested', body.reason ?? null)
      else { expect(body).toEqual({ confirmed: true }); transition('requested') }
    }
    return route.fulfill({ json: { request: state.row } })
  })
  return { state, transition }
}

test('own request requires confirmation, supports clarification and withdrawal without self deletion', async ({ page }) => {
  const { state, transition } = await setup(page)
  await launch(page, '/settings')
  await page.getByRole('button', { name: 'Запросить удаление аккаунта', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('14 дней')
  expect(state.writes).toHaveLength(0)
  await dialog.getByRole('button', { name: 'Отправить заявку', exact: true }).click()
  await expect(page.locator('.settings-erasure-status')).toContainText('Заявка отправлена')
  transition('clarification', 'Подтверди запрос владельца')
  await page.reload()
  await expect(page.locator('.settings-erasure-status')).toContainText('Требуется уточнение')
  await page.getByRole('button', { name: 'Написать по заявке' }).click()
  await page.getByRole('textbox').fill('Подтверждаю запрос')
  await page.getByRole('button', { name: 'Отправить сообщение' }).click()
  await expect(page.locator('.settings-erasure-status')).toContainText('Заявка отправлена')
  await page.getByRole('button', { name: 'Отозвать заявку' }).click()
  await expect(page.locator('.settings-erasure-status')).toContainText('Заявка отозвана')
  expect(state.directDeletes).toBe(0)
})

test('request errors retain confirmation and privacy rules remain accessible', async ({ page }) => {
  const { state } = await setup(page)
  await launch(page, '/settings')
  await page.getByRole('link', { name: 'Конфиденциальность и правила', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/privacy/)
  await expect(page.locator('main')).toContainText('модератор')
  await page.goBack()
  await page.getByRole('button', { name: 'Запросить удаление аккаунта' }).click()
  state.fail = true
  await page.getByRole('button', { name: 'Отправить заявку' }).click()
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Не удалось отправить заявку')
  state.fail = false
  await page.getByRole('button', { name: 'Отправить заявку' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('moderator executes exact request with confirmation and reads a separate retained card', async ({ page }, info) => {
  test.setTimeout(120000)
  const { state, transition } = await setup(page, true)
  transition('requested')
  await launch(page, '/admin?section=erasure')
  for (const width of [320,360,390,430,1366,1920]) {
    await page.setViewportSize({ width, height: 900 })
    if (width === 390) await page.screenshot({ path: info.outputPath('erasure-queue-390.png'), fullPage: true })
    await page.getByRole('button', { name: 'Открыть задачу' }).click()
    const drawer = page.getByRole('dialog', { name: 'Удаление аккаунтов', exact: true })
    await expect(drawer).toContainText('Синтетическая анкета')
    await expect(drawer.getByRole('button', { name: 'Удалить аккаунт', exact: true })).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1)
    if ([390,1366].includes(width)) await page.screenshot({ path: info.outputPath('erasure-'+width+'.png') })
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
  }
  await page.getByRole('button', { name: 'Открыть задачу' }).click()
  const drawer = page.getByRole('dialog', { name: 'Удаление аккаунтов', exact: true })
  await drawer.getByRole('button', { name: 'Удалить аккаунт', exact: true }).click()
  expect(state.writes.filter(row => row.action === 'execute')).toHaveLength(0)
  await page.getByRole('dialog', { name: 'Удалить аккаунт «Синтетическая анкета»?', exact: true }).getByRole('button', { name: 'Удалить аккаунт', exact: true }).click()
  await expect(drawer).toContainText('Выполнено')
  expect(state.writes.find(row => row.action === 'execute')).toMatchObject({ confirm_user_id: author })
  await drawer.getByRole('button', { name: 'Открыть закрытую карточку' }).click()
  await expect(drawer).toContainText('Аккаунт удалён')
})

test('deleted partner remains anonymous in chats and match while sending is disabled', async ({ page }) => {
  const mock = scenario({ matched: true, archived: true })
  await mock.install(page, responder)
  const pair = { ...mock.match(responder), meeting_cancelled: true,
    participants: mock.match(responder).participants.map(person => person.role === 'author' ? { ...person, profile: null, deleted: true } : { ...person, deleted: false }) }
  await page.route('**/api/v1/me/chats', route => route.fulfill({ json: { items: [{ match: pair, last_activity_at: pair.created_at, last_message: null }], next_cursor: null } }))
  await page.route('**/api/v1/me/matches*', route => route.fulfill({ json: { items: [pair], next_cursor: null } }))
  await page.route('**/api/v1/matches/'+matchId, route => route.fulfill({ json: { match: pair } }))
  await page.route('**/api/v1/matches/'+matchId+'/chat', route => route.fulfill({ json: { match_id: matchId, last_sequence: 0, last_read_sequence: 0, other_last_read_sequence: 0, unread_count: 0, can_send: false, archived: true, meeting_cancelled: true } }))
  await launch(page, '/chats')
  await expect(page.locator('main')).toContainText('Удалённый пользователь')
  await launch(page, '/match/'+matchId)
  await expect(page.locator('.match-deleted-name')).toHaveText('Удалённый пользователь')
  await launch(page, '/match/'+matchId+'/chat')
  await expect(page.locator('.chat-page')).toContainText('Удалённый пользователь')
  await expect(page.locator('#chat-text')).toBeDisabled()
})

test('moderator own deletion closes revoked workspace without automatic new registration', async ({ page }) => {
  const { transition } = await setup(page, true, true)
  transition('requested')
  let logins = 0
  page.on('request', request => { if (request.url().endsWith('/auth/telegram')) logins++ })
  await launch(page, '/admin?section=erasure')
  await page.getByRole('button', { name: 'Открыть задачу' }).click()
  await page.getByRole('dialog', { name: 'Удаление аккаунтов', exact: true }).getByRole('button', { name: 'Удалить аккаунт', exact: true }).click()
  await page.getByRole('dialog', { name: 'Удалить аккаунт «Синтетическая анкета»?', exact: true }).getByRole('button', { name: 'Удалить аккаунт', exact: true }).click()
  await expect(page).toHaveURL(/settings/)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.admin-workspace')).toHaveCount(0)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  expect(logins).toBe(1)
})

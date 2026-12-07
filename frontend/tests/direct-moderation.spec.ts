import { expect, test, type Page } from '@playwright/test'
import { author, responder, planId, scenario, launch } from './connectionScenario'
import type { ModerationCase, ModerationParticipant, OwnModeration } from '../src/api/moderationActions'

const id = '00000000-0000-4000-8000-000000008211'
const at = '2026-12-01T10:00:00Z'
function item(action: ModerationCase['action'] = 'require_photo'): ModerationCase {
  return { id, case_id: id, action, label: action === 'require_photo' ? 'Нужно заменить и подтвердить фото' : 'Нужно исправить анкету', reason: 'Исправь основное фото анкеты', created_at: at, expires_at: null, version: 2, case_version: 2, active: true, lifted: false, progress: 'Нужно заменить фото', next_actor: 'Ты', review_requested: false, plan_id: null, user_id: author, user_version: 2, profile_version: 1, allowed_resolutions: ['reverse'], history: [{ action, reason: 'Понятная причина для пользователя', internal_note: 'Внутренняя заметка сотрудника', at }], delivery: [{ state: 'suppressed', reason: 'notifications_disabled', sent_at: null }] }
}
async function setup(page: Page, options: { role?: string; enabled?: boolean; own?: boolean } = {}) {
  await scenario().install(page, options.own ? author : responder)
  const enabled = options.enabled ?? true
  const participant: ModerationParticipant = { user_id: author, version: 1, profile_version: 1, name: 'Синтетический участник', age: 24, bio: 'Текущая анкета для проверки интерфейса', photo_url: '/images/gallery.jpeg', allowed_actions: ['warning','require_profile','temporary_block','hide_plan', ...(enabled ? ['require_photo' as const] : []), ...(options.role === 'moderator' ? [] : ['permanent_block' as const])], unavailable_reason: null, photo_requirement_unavailable_reason: enabled ? null : 'Проверка фото выключена. Требование подтвердить фото сейчас недоступно', cases: [], plan: { id: planId, title: 'Связанный синтетический план', version: 1 } }
  const state = { participant, own: { restricted: false, items: [] } as OwnModeration, commands: [] as Record<string, unknown>[], fail: false }
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname
    const json = (value: unknown, status = 200) => route.fulfill({ json: value, status })
    if (path === '/api/v1/me/moderation') return json(state.own)
    if (path.startsWith('/api/v1/me/moderation/') && path.endsWith('/review')) {
      const body = request.postDataJSON(); state.commands.push(body)
      if (state.fail) return json({ error: { code: 'MODERATION_VERSION_CONFLICT', message: 'Данные изменились. Обнови решение' } },409)
      state.own.items = state.own.items.map(row => ({ ...row, review_requested: true, progress: 'Запрошен повторный разбор', next_actor: 'Модератор', version: row.version + 1 }))
      return json(state.own)
    }
    if (path === '/api/v1/admin/session') return json({ role: options.role || 'owner', permissions: options.role === 'moderator' ? ['moderation'] : ['users','plans','moderation'] })
    if (path === '/api/v1/admin/moderation/queue') return json({ items: [], total: 0, counts: { reports:0,photos:0,places:0,reviews:0,erasures:0,cases:0 }, next_cursor:null,server_time:at })
    if (path === '/api/v1/admin/places') return json({ items:[],total:0,next_offset:null })
    if (path === `/api/v1/admin/moderation/users/${author}`) return json(participant)
    if (path === `/api/v1/admin/moderation/cases/${id}`) return json(participant.cases[0])
    if (path.endsWith('/actions') && path.includes('/admin/moderation/')) {
      const body = request.postDataJSON(); state.commands.push(body)
      if (state.fail) return json({ error: { code:'MODERATION_VERSION_CONFLICT', message:'Данные изменились. Обнови карточку' } },409)
      const result = { ...item(body.action), reason: body.reason, label: 'Решение сохранено', history: [{ action:body.action, reason:body.reason, internal_note:body.internal_note, at }] }
      participant.cases.unshift(result); participant.version++; return json(result)
    }
    if (path.endsWith('/resolve') && path.includes('/admin/moderation/')) {
      state.commands.push(request.postDataJSON()); const result = { ...participant.cases[0], lifted:true, active:false, progress:'Решение отменено' }; participant.cases[0]=result;return json(result)
    }
    return route.fallback()
  })
  return state
}

test('owner directly restricts participant with a reason, private note and explicit confirmation', async ({ page }) => {
  const state=await setup(page)
  await launch(page,`/admin?section=moderation&participant=${author}&plan_context=${planId}`)
  const drawer=page.locator('dialog.admin-drawer')
  await expect(drawer.getByText('Синтетический участник, 24')).toBeVisible()
  await drawer.getByRole('button',{name:'Принять решение',exact:true}).click()
  await drawer.getByRole('combobox',{name:'Мера',exact:true}).selectOption('temporary_block')
  await drawer.getByLabel('Окончание блокировки').fill('2099-01-20T12:00')
  await drawer.getByLabel('Причина для пользователя').fill('Не отправляй нежелательные сообщения')
  await drawer.locator('summary').filter({ hasText: /^Внутренняя заметка — необязательно$/ }).click()
  await drawer.getByLabel('Внутренняя заметка — необязательно').fill('Закрытая заметка проверки')
  await drawer.getByRole('button',{name:'Временная блокировка',exact:true}).click()
  expect(state.commands).toHaveLength(0)
  const modal=page.getByRole('dialog',{name:'Временная блокировка?',exact:true})
  await expect(modal).toContainText('Синтетический участник')
  await modal.getByRole('button',{name:'Подтвердить решение'}).click()
  await expect(drawer.getByRole('button',{name:'Следующая задача'})).toBeVisible()
  expect(state.commands).toHaveLength(1)
  expect(state.commands[0]).toMatchObject({ confirm_user_id:author, expected_version:1,profile_version:1,action:'temporary_block',reason:'Не отправляй нежелательные сообщения',internal_note:'Закрытая заметка проверки' })
  expect(state.commands[0].expires_at).toBeTruthy()
})

test('moderator sees unavailable photo requirement before applying and cannot select permanent blocking', async ({ page }) => {
  await setup(page,{role:'moderator',enabled:false})
  await launch(page,`/admin?section=moderation&participant=${author}`)
  const drawer=page.locator('dialog.admin-drawer')
  await expect(drawer.getByText('Проверка фото выключена.',{exact:false})).toBeVisible()
  await drawer.getByRole('button',{name:'Принять решение',exact:true}).click()
  await expect(drawer.locator('select option[value=permanent_block]')).toHaveCount(0)
  await expect(drawer.locator('select option[value=require_photo]')).toHaveCount(0)
  await expect(drawer.getByRole('button',{name:'Предупреждение',exact:true})).toBeDisabled()
  await expect(drawer.getByText('Укажи понятную пользователю причину от 3 символов')).toBeVisible()
})

test('restricted participant sees photo steps, correction links and appeal without private notes', async ({ page }) => {
  const state=await setup(page,{own:true})
  state.own={restricted:true,items:[{...item(),history:[{action:'require_photo',reason:'Понятная причина для пользователя',at}]}]}
  await launch(page,'/settings/moderation')
  await expect(page.getByRole('heading',{name:'Вернуть доступ'})).toBeVisible()
  await expect(page.getByRole('link',{name:'Заменить фото',exact:true})).toHaveAttribute('href',`/profile?correction=${id}&field=photo`)
  await expect(page.getByRole('heading',{name:'Замени фотографию',exact:true})).toBeVisible()
  await expect(page.getByText('Внутренняя заметка сотрудника')).toHaveCount(0)
  await page.getByText('Не получается исправить или не согласен?',{exact:true}).click()
  await page.getByRole('button',{name:'Запросить повторный разбор',exact:true}).click()
  const modal=page.getByRole('dialog',{name:'Запросить повторный разбор',exact:true})
  await modal.getByLabel('Что нужно пересмотреть').fill('Прошу повторно рассмотреть это требование')
  await modal.getByRole('button',{name:'Отправить на рассмотрение'}).click()
  await expect(modal).toHaveCount(0)
  await expect(page.getByRole('heading',{name:'Повторный разбор',exact:true})).toBeVisible()
  await expect(page.getByText('Следующий шаг — у модератора.',{exact:false})).toBeVisible()
  expect(state.commands).toHaveLength(1)
})

test('admin correction and history keep actions visible at narrow, short and desktop sizes', async ({ page },info) => {
  test.setTimeout(120000)
  const state=await setup(page)
  state.participant.cases=[item()]
  for(const width of [320,360,375,1366,1920]) {
    await page.setViewportSize({width,height:width>1000?900:720})
    await launch(page,`/admin?section=moderation&case=${id}`)
    const drawer=page.locator('dialog.admin-drawer')
    await expect(drawer.getByRole('heading',{name:'Синтетический участник, 24'})).toBeVisible()
    await expect(drawer.getByRole('button',{name:'Принять решение',exact:true})).toBeInViewport()
    expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1)
    expect(await drawer.evaluate(node=>node.scrollWidth-node.clientWidth)).toBeLessThanOrEqual(1)
    if([375,1366].includes(width)) await page.screenshot({path:info.outputPath(`participant-${width}.png`)})
    await drawer.getByText('Доставка уведомления',{exact:true}).click()
    await expect(drawer.getByText('Не отправлено',{exact:false})).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
  }
})

test('saved profile correction preserves the request on conflict and sends the same command on retry', async ({ page }) => {
  const state = await setup(page, { own: true })
  state.own = { restricted: true, items: [{ ...item('require_profile'), can_submit_correction: true, progress: 'Исправления сохранены — отправь на проверку', history: [] }] }
  await launch(page, '/settings/moderation')
  await page.getByRole('button', { name: 'Отправить исправления', exact: true }).click()
  const modal = page.getByRole('dialog', { name: 'Отправить исправления на проверку', exact: true })
  await expect(modal).toHaveJSProperty('open', true)
  await expect(modal.getByLabel('Что исправлено')).toBeFocused()
  state.fail = true
  await modal.getByRole('button', { name: 'Отправить на рассмотрение' }).click()
  await expect(modal.getByRole('alert')).toContainText('Данные изменились')
  await expect(modal.getByLabel('Что исправлено')).toHaveValue('Исправления анкеты сохранены')
  await expect(modal.getByRole('button', { name: 'Отправить на рассмотрение' })).toBeEnabled()
  state.fail = false
  await modal.getByRole('button', { name: 'Отправить на рассмотрение' }).click()
  await expect(modal).toHaveCount(0)
  expect(state.commands).toHaveLength(2)
  expect(state.commands[0].command_id).toBe(state.commands[1].command_id)
  expect(state.commands[1]).toMatchObject({ action: 'submit_correction', expected_version: 2 })
})

test('native photo approval clearly completes only the photo correction and keeps confirmation', async ({ page }) => {
  await setup(page)
  let decisions = 0
  await page.route(`**/api/v1/admin/photo-verifications/${id}`, route => route.fulfill({ json: {
    id, state: 'pending', version: 2, user_id: author, user_name: 'Синтетический участник', can_decide: true,
    correction_required: true, instruction: 'Покажи открытую ладонь рядом с лицом', primary_url: '/images/gallery.jpeg', selfie_url: '/images/gallery.jpeg',
  } }))
  await page.route(`**/api/v1/admin/photo-verifications/${id}/decision`, route => {
    decisions++
    return route.fulfill({ json: { id, state: 'approved', version: 3 } })
  })
  await launch(page, `/admin?section=moderation&tab=photos&verification=${id}`)
  const drawer = page.locator('dialog.admin-drawer')
  await expect(drawer.getByText('Другие ограничения и отдельно скрытые планы сохранятся', { exact: false })).toBeVisible()
  await drawer.getByRole('button', { name: 'Подтвердить фото и вернуть доступ', exact: true }).click()
  expect(decisions).toBe(0)
  const modal = page.getByRole('dialog', { name: 'Подтвердить фото?', exact: true })
  await expect(modal).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
  await expect(drawer).toBeVisible()
  expect(decisions).toBe(0)
  await drawer.getByRole('link', { name: 'Решения по участнику', exact: true }).click()
  await expect(drawer.getByRole('heading', { name: 'Синтетический участник, 24' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: 'Тип задачи', exact: true })).toBeVisible()
})

test('restricted incoming response explains availability and keeps rejection without acceptance', async ({ page }) => {
  const mock = scenario()
  mock.state.attempts.push({ id, status: 'waiting', version: 1 })
  await mock.install(page, author)
  await page.route('**/api/v1/me/moderation', route => route.fulfill({ json: { restricted: false, items: [] } }))
  await page.route('**/api/v1/me/responses?*', route => route.fulfill({ json: {
    items: [{ ...mock.response(mock.state.attempts[0], author), profile: null, interaction_restricted: true, participant_unavailable: true }], next_cursor: null,
  } }))
  await launch(page, '/plans?tab=incoming')
  await expect(page.getByText('Участник временно недоступен', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Принять', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Отклонить', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Посмотреть анкету', exact: true })).toHaveCount(0)
})

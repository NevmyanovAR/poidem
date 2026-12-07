import { expect, test } from '@playwright/test'
import { scenario, responder, launch } from './connectionScenario'

test('profile shows 10 MB, accepts that size and rejects one extra byte', async ({ page }) => {
  await scenario().install(page, responder)
  await launch(page, '/profile')
  await expect(page.getByText('Вход через Telegram', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Продолжить', exact: true }).click()
  await expect(page.getByText('JPG, PNG или WebP, до 10 МБ', { exact: false })).toBeVisible()
  const png = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 16; canvas.height = 16
    const context = canvas.getContext('2d')!
    context.fillStyle = '#B8E4FF'; context.fillRect(0, 0, 16, 16)
    return canvas.toDataURL('image/png').split(',')[1]
  }), 'base64')
  const file = Buffer.concat([png, Buffer.alloc(10 * 1024 * 1024 - png.length)])
  const input = page.locator('input[type=file]')
  await input.setInputFiles({ name: 'boundary.png', mimeType: 'image/png', buffer: file })
  const preview = page.getByRole('img', { name: 'Предпросмотр твоей фотографии', exact: true })
  await expect.poll(() => preview.evaluate(node => (node as HTMLImageElement).src.startsWith('data:image/png;base64,'))).toBe(true)
  await input.setInputFiles({ name: 'too-large.png', mimeType: 'image/png', buffer: Buffer.concat([file, Buffer.alloc(1)]) })
  await expect(page.getByRole('alert')).toHaveText('Выбери фото размером до 10 МБ')
})

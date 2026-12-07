import { defineConfig, devices } from '@playwright/test'

const port = Number(process.env.POIDEM_DEVICE_PORT ?? 4173)
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Invalid device test port')
const origin = `http://127.0.0.1:${port}`

export default defineConfig({
  // WebKit keyboard/history sequences run on mobile emulation alongside DB checks.
  timeout: 90000,
  testDir: './tests', testMatch: ['**/moderation-ux.spec.ts', '**/verification-invitation.spec.ts', '**/direct-moderation.spec.ts', '**/moderation-workspace.spec.ts', '**/action-feedback.spec.ts', '**/ux-covers-admin.spec.ts', '**/moderation-notifications.spec.ts', '**/account-erasure.spec.ts', '**/meeting-management.spec.ts', '**/meeting-reviews.spec.ts', '**/admin-drawer.spec.ts', '**/visual-polish.spec.ts', '**/free-places-reputation.spec.ts', '**/local-places.spec.ts', '**/photo-verification.spec.ts', '**/plans.spec.ts', '**/final-mobile.spec.ts', '**/connections.spec.ts', '**/chat-archive.spec.ts', '**/cards-ux.spec.ts', '**/response-history.spec.ts', '**/moderation.spec.ts', '**/settings-ux.spec.ts', '**/meeting-feedback.spec.ts', '**/plan-detail-ux.spec.ts', '**/navigation-chats.spec.ts', '**/admin-dashboard.spec.ts', '**/admin-management.spec.ts', '**/user-ux-stage10.spec.ts'], workers: 1,
  outputDir: 'test-results/devices',
  retries: 0, forbidOnly: true, reporter: [['list'], ['junit', { outputFile: '../.local/stage131/frontend-devices.xml' }]],
  use: { baseURL: origin, headless: true, screenshot: 'only-on-failure', trace: 'retain-on-failure' },
  projects: [
    { name: 'iphone-webkit', use: { ...devices['iPhone 13'], browserName: 'webkit' } },
    { name: 'android-chrome', use: { ...devices['Pixel 5'], browserName: 'chromium', channel: 'chrome' } },
  ],
  webServer: { command: `node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port ${port} --strictPort`, url: origin, reuseExistingServer: false, timeout: 30000 },
})

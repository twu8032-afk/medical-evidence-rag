import { expect, test } from '@playwright/test'

test('loads the MVP-0 service status screen', async ({ page }) => {
  await page.route('**/api/health', async (route) => {
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        status: 'ok',
        service: 'api',
        request_id: 'e2e-request',
        database: 'connected',
      }),
    })
  })

  await page.goto('/')

  await expect(page.getByRole('heading', { name: '医疗循证资料检索助手' })).toBeVisible()
  await expect(page.getByText('已连接')).toBeVisible()
})

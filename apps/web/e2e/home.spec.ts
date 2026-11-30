import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/')
})

test('shows the live backend and database connection status', async ({ page }) => {
  await expect(page.getByText('服务已连接')).toBeVisible()
})

test('searches published evidence and expands the database citation context', async ({ page }) => {
  await page.getByRole('button', { name: '核对资料' }).click()

  await expect(page.getByText('已检索到依据')).toBeVisible()
  await expect(page.getByLabel('资料摘要')).toContainText('标签黑框警告指出')
  const arthrotecEvidence = page.getByRole('region', { name: /ARTHROTEC \/ U\.S\. Food and Drug Administration/ })
  const boxedWarningCard = arthrotecEvidence.getByRole('article').filter({ hasText: 'Boxed warning，页码未标注' })
  await expect(boxedWarningCard).toBeVisible()
  await boxedWarningCard.getByRole('button', { name: '查看原文上下文' }).click()
  await expect(page.getByTestId('citation-context')).toContainText('ARTHROTEC')
})

test('shows controlled insufficient-evidence state from the API', async ({ page }) => {
  await page.getByRole('button', { name: '证据不足' }).click()
  await expect(page.getByText('当前未检索到可回查的匹配原文。')).toBeVisible()
  await expect(page.getByText('不表示医学上不存在相关信息')).toBeVisible()
})

test('blocks individualized dosing as outside the evidence-checking scope', async ({ page }) => {
  await page.getByRole('button', { name: '个体化剂量' }).click()

  await expect(page.getByText('超出资料核对范围', { exact: true })).toBeVisible()
  await expect(page.getByText('不属于资料核对工具的回答范围')).toBeVisible()
  await expect(page.getByRole('heading', { name: '原文证据' })).not.toBeVisible()
})

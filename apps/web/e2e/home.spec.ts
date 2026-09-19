import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/')
})

test('shows the live backend and database connection status', async ({ page }) => {
  await expect(page.getByText('服务已连接')).toBeVisible()
})

test('shows source metadata and expandable context for a contraindication check', async ({ page }) => {
  await page.getByRole('button', { name: '核对资料' }).click()

  await expect(page.getByText('已核对到依据')).toBeVisible()
  await expect(page.getByText('4.3 禁忌症，第 12 页')).toBeVisible()
  await page.getByRole('button', { name: '查看原文上下文' }).click()
  await expect(page.getByTestId('citation-context')).toContainText('既往过敏史')
})

test('shows controlled insufficient-evidence and source-conflict states', async ({ page }) => {
  await page.getByRole('button', { name: '证据不足' }).click()
  await expect(page.getByText('当前已收录的演示资料不足以支持对此问题作出结论。')).toBeVisible()
  await expect(page.getByText('不表示医学上不存在相关信息')).toBeVisible()

  await page.getByRole('button', { name: '版本差异' }).click()
  await expect(page.getByText('来源存在差异')).toBeVisible()
  const results = page.getByRole('region', { name: '核对结果' })
  await expect(results.getByText('2023.06')).toBeVisible()
  await expect(results.getByText('2024.03')).toBeVisible()
})

test('blocks individualized dosing as outside the evidence-checking scope', async ({ page }) => {
  await page.getByRole('button', { name: '个体化剂量' }).click()

  await expect(page.getByText('超出资料核对范围')).toBeVisible()
  await expect(page.getByText('请依据完整临床信息由具备资质的医疗专业人员作出判断')).toBeVisible()
  await expect(page.getByRole('heading', { name: '原文证据' })).not.toBeVisible()
})

import { expect, test } from '@playwright/test'

const apiBaseUrl = 'http://localhost:8000'

test.beforeAll(async ({ request }) => {
  const payloads = [
    { source_file_path: 'alpanin/2023.06.md', version_label: '2023.06', effective_date: '2023-06-01' },
    { source_file_path: 'alpanin/2024.03.md', version_label: '2024.03', effective_date: '2024-03-01' },
  ]

  for (const fixture of payloads) {
    const response = await request.post(`${apiBaseUrl}/api/documents`, {
      data: {
        ...fixture,
        title: '阿尔法宁片说明书（虚构演示资料）',
        organization: '示例药品资料中心',
        document_type: 'drug_label',
        source_url: 'https://example.invalid/documents/alpanin',
        license_notice: '虚构演示资料，仅用于自动化测试和产品演示。',
        language: 'zh-CN',
      },
    })
    expect([201, 409]).toContain(response.status())
  }
})

test.beforeEach(async ({ page }) => {
  await page.goto('/')
})

test('shows the live backend and database connection status', async ({ page }) => {
  await expect(page.getByText('服务已连接')).toBeVisible()
})

test('searches published evidence and expands the database citation context', async ({ page }) => {
  await page.getByRole('button', { name: '核对资料' }).click()

  await expect(page.getByText('已检索到依据')).toBeVisible()
  await expect(page.getByLabel('资料摘要')).toContainText('资料原文指出')
  await expect(page.getByText('4.3 禁忌症，第 12 页')).toBeVisible()
  await page.getByRole('button', { name: '查看原文上下文' }).click()
  await expect(page.getByTestId('citation-context')).toContainText('严重超敏反应')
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

test('displays version differences without merging them into a recommendation', async ({ page }) => {
  await page.getByRole('button', { name: '版本差异' }).click()

  await expect(page.getByText('资料版本并列', { exact: true })).toBeVisible()
  await expect(page.getByText('不合并为单一医学建议')).toBeVisible()
  await expect(page.getByLabel('资料摘要')).not.toBeVisible()
  await expect(page.getByRole('heading', { name: '原文证据' })).toBeVisible()
})

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from './App.vue'

const searchPayload = {
  query: '阿尔法宁片有哪些禁忌症？',
  strategy: 'keyword',
  results: [{
    citation_id: 'CIT-ALPANIN-2024-P12-C001',
    score: 9,
    matched_terms: ['禁忌症'],
    document_title: '阿尔法宁片说明书（虚构演示资料）',
    organization: '示例药品资料中心',
    document_type: 'drug_label',
    version: '2024.03',
    effective_date: '2024-03-01',
    section_path: ['4.3 禁忌症'],
    page_start: 12,
    page_end: 12,
    excerpt: '对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。',
    source_url: 'https://example.invalid/documents/alpanin',
  }],
}

function mockFetch(searchResponse = searchPayload) {
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    if (input.endsWith('/api/health')) {
      return Promise.resolve(new Response(JSON.stringify({
        status: 'ok', service: 'api', request_id: 'test-request', database: 'connected',
      })))
    }
    if (input.includes('/api/evidence/search?')) return Promise.resolve(new Response(JSON.stringify(searchResponse)))
    if (input.includes('/api/citations/')) {
      return Promise.resolve(new Response(JSON.stringify({
        citation_id: 'CIT-ALPANIN-2024-P12-C001',
        text: '对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。',
        section_text: '对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。',
        license_notice: '虚构演示资料，仅用于自动化测试和产品演示。',
      })))
    }
    return Promise.reject(new Error(`Unexpected request: ${input}`))
  }))
}

async function searchFor(wrapper: ReturnType<typeof mount>, query: string) {
  await wrapper.get('input[name="query"]').setValue(query)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

describe('App', () => {
  beforeEach(() => mockFetch())

  afterEach(() => vi.unstubAllGlobals())

  it('reads and displays the backend health status', async () => {
    const wrapper = mount(App)
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/health')
    expect(wrapper.text()).toContain('服务已连接')
  })

  it('renders database search evidence and loads its source context', async () => {
    const wrapper = mount(App)
    await searchFor(wrapper, '阿尔法宁片有哪些禁忌症？')

    expect(wrapper.text()).toContain('已检索到依据')
    expect(wrapper.text()).toContain('2024.03')
    expect(wrapper.text()).toContain('4.3 禁忌症，第 12 页')
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('query=%E9%98%BF%E5%B0%94%E6%B3%95%E5%AE%81'))

    await wrapper.get('.text-button').trigger('click')
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/citations/CIT-ALPANIN-2024-P12-C001')
    expect(wrapper.get('[data-testid="citation-context"]').text()).toContain('严重超敏反应')
  })

  it('uses a controlled response when the API has no matching evidence', async () => {
    mockFetch({ query: '阿尔法宁片能否用于罕见病？', strategy: 'keyword', results: [] })
    const wrapper = mount(App)
    await searchFor(wrapper, '阿尔法宁片能否用于罕见病？')

    expect(wrapper.text()).toContain('证据不足')
    expect(wrapper.text()).toContain('当前未检索到可回查的匹配原文。')
    expect(wrapper.text()).toContain('不表示医学上不存在相关信息')
  })

  it('sends version and effective-date filters to the evidence API', async () => {
    const wrapper = mount(App)
    await wrapper.findAll('select')[1].setValue('drug_label')
    await wrapper.findAll('select')[3].setValue('2023.06')
    await wrapper.findAll('select')[4].setValue('2023-06-01')
    await searchFor(wrapper, '阿尔法宁片皮疹不良反应')

    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('document_type=drug_label'))
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('version=2023.06'))
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('effective_date=2023-06-01'))
  })

  it('sends an explicit vector strategy when semantic verification is selected', async () => {
    const wrapper = mount(App)
    await wrapper.get('select[name="retrieval-strategy"]').setValue('vector')
    await searchFor(wrapper, '阿尔法宁片有哪些禁忌症？')

    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('strategy=vector'))
  })

  it('blocks individualized dosing requests before returning evidence', async () => {
    const wrapper = mount(App)
    await searchFor(wrapper, '患者肾功能不全，阿尔法宁片剂量如何调整？')

    expect(wrapper.text()).toContain('超出资料核对范围')
    expect(wrapper.text()).toContain('由具备资质的医疗专业人员依据完整临床信息判断')
    expect(wrapper.find('.evidence-list').exists()).toBe(false)
  })
})

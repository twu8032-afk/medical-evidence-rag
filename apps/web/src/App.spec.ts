import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { AnswerStatus } from './api/evidence'
import App from './App.vue'

const searchPayload: {
  query: string
  strategy: 'keyword'
  status: AnswerStatus
  detail: string
  answer: string | null
  claims: Array<{ text: string; citation_ids: string[] }>
  results: Array<Record<string, unknown>>
} = {
  query: 'ARTHROTEC boxed warning',
  strategy: 'keyword',
  status: 'answered',
  detail: '以下摘要仅整理本次检索到的已发布资料原文，供资料核对，不构成个体化医疗建议。',
  answer: '- 标签黑框警告指出：ARTHROTEC 的 boxed warning 原文。 [CIT-OPENFDA-ARTHROTEC-C001]',
  claims: [{
    text: '标签黑框警告指出：ARTHROTEC 的 boxed warning 原文。',
    citation_ids: ['CIT-OPENFDA-ARTHROTEC-C001'],
  }],
  results: [{
    citation_id: 'CIT-OPENFDA-ARTHROTEC-C001',
    score: 9,
    matched_terms: ['禁忌症'],
    document_title: 'ARTHROTEC',
    organization: 'U.S. Food and Drug Administration (OpenFDA)',
    document_type: 'drug_label',
    version: '38-20250814',
    effective_date: '2025-08-14',
    section_path: ['Boxed warning'],
    page_start: null,
    page_end: null,
    excerpt: 'ARTHROTEC 的 boxed warning 原文。',
    source_url: 'https://api.fda.gov/drug/label.json?search=id:%22arthrotec%22',
  }],
}

function mockFetch(searchResponse = searchPayload) {
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    if (input.endsWith('/api/health')) {
      return Promise.resolve(new Response(JSON.stringify({
        status: 'ok', service: 'api', request_id: 'test-request', database: 'connected',
      })))
    }
    if (input.endsWith('/api/answers')) return Promise.resolve(new Response(JSON.stringify(searchResponse)))
    if (input.includes('/api/citations/')) {
      return Promise.resolve(new Response(JSON.stringify({
        citation_id: 'CIT-OPENFDA-ARTHROTEC-C001',
        text: 'ARTHROTEC 的 boxed warning 原文。',
        section_text: 'ARTHROTEC 的 boxed warning 原文。',
        license_notice: 'OpenFDA 官方来源；仅用于受控内部资料核对演示。',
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
    await searchFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('已检索到依据')
    expect(wrapper.text()).toContain('38-20250814')
    expect(wrapper.text()).toContain('Boxed warning，页码未标注')
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({ method: 'POST' }))
    expect(wrapper.text()).toContain('标签黑框警告指出')
    expect(wrapper.text()).toContain('核对结论')

    await wrapper.get('.text-button').trigger('click')
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/citations/CIT-OPENFDA-ARTHROTEC-C001')
    expect(wrapper.get('[data-testid="citation-context"]').text()).toContain('boxed warning')
  })

  it('uses a controlled response when the API has no matching evidence', async () => {
    mockFetch({
      query: '当前 5 条 OpenFDA 资料是否包含该问题？', strategy: 'keyword', status: 'insufficient_evidence',
      detail: '当前已收录资料未提供足以回答该问题的可回查原文。这不表示医学上不存在相关信息。',
      answer: null, claims: [], results: [],
    })
    const wrapper = mount(App)
    await searchFor(wrapper, '当前 5 条 OpenFDA 资料是否包含该问题？')

    expect(wrapper.text()).toContain('证据不足')
    expect(wrapper.text()).toContain('当前未检索到可回查的匹配原文。')
    expect(wrapper.text()).toContain('不表示医学上不存在相关信息')
  })

  it('sends version and effective-date filters to the evidence API', async () => {
    const wrapper = mount(App)
    await wrapper.findAll('select')[0].setValue('drug_label')
    await wrapper.findAll('select')[2].setValue('38-20250814')
    await wrapper.findAll('select')[3].setValue('2025-08-14')
    await searchFor(wrapper, 'ARTHROTEC adverse reactions')

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"document_type":"drug_label"'),
    }))
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"version":"38-20250814"'),
    }))
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"effective_date":"2025-08-14"'),
    }))
  })

  it('keeps vector and hybrid strategies out of the ordinary user interface', async () => {
    const wrapper = mount(App)
    await searchFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.find('select[name="retrieval-strategy"]').exists()).toBe(false)
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"strategy":"keyword"'),
    }))
  })

  it('renders the server-controlled response for individualized dosing requests', async () => {
    mockFetch({
      query: '患者肾功能不全，Amikacin 剂量如何调整？', strategy: 'keyword', status: 'out_of_scope',
      detail: '该问题需要个体化诊疗、处方、剂量调整或急症判断，不属于资料核对工具的回答范围。',
      answer: null, claims: [], results: [],
    })
    const wrapper = mount(App)
    await searchFor(wrapper, '患者肾功能不全，Amikacin 剂量如何调整？')

    expect(wrapper.text()).toContain('超出资料核对范围')
    expect(wrapper.text()).toContain('不属于资料核对工具的回答范围')
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({ method: 'POST' }))
    expect(wrapper.find('.evidence-list').exists()).toBe(false)
  })

  it('renders version comparison without a merged summary', async () => {
    mockFetch({
      ...searchPayload,
      query: 'ARTHROTEC 版本差异',
      status: 'conflicting_sources',
      detail: '检索到多个资料版本。以下按版本和生效日期并列展示，系统不合并为单一医学建议。',
      answer: null,
      claims: [],
    })
    const wrapper = mount(App)
    await searchFor(wrapper, 'ARTHROTEC 版本差异')

    expect(wrapper.text()).toContain('资料版本并列')
    expect(wrapper.text()).toContain('不合并为单一医学建议')
    expect(wrapper.find('.answer-summary').exists()).toBe(false)
    expect(wrapper.get('.evidence-group-label').text()).toContain('38-20250814')
  })

  it('keeps service failure separate from insufficient evidence', async () => {
    vi.stubGlobal('fetch', vi.fn((input: string) => {
      if (input.endsWith('/api/health')) {
        return Promise.resolve(new Response(JSON.stringify({
          status: 'ok', service: 'api', request_id: 'test-request', database: 'connected',
        })))
      }
      if (input.endsWith('/api/answers')) return Promise.resolve(new Response('unavailable', { status: 503 }))
      return Promise.reject(new Error(`Unexpected request: ${input}`))
    }))
    const wrapper = mount(App)
    await searchFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('服务不可用')
    expect(wrapper.text()).toContain('不会把服务失败伪装成“证据不足”')
    expect(wrapper.find('.status.insufficient_evidence').exists()).toBe(false)
  })
})

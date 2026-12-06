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
  answer: '- 标签黑框警告指出：ARTHROTEC 妊娠期禁用，并提示严重心血管和胃肠道事件风险。 [CIT-OPENFDA-ARTHROTEC-C001]',
  claims: [{
    text: '标签黑框警告指出：ARTHROTEC 妊娠期禁用，并提示严重心血管和胃肠道事件风险。',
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

const generationPayload = {
  status: 'answered' as const,
  claims: [{
    text: 'ARTHROTEC 标签包含妊娠期禁用及严重风险提示。',
    citation_ids: ['CIT-OPENFDA-ARTHROTEC-C001'],
  }],
  limitations: ['仅依据本次检索到的受控资料生成。'],
  evidence: [{
    citation_id: 'CIT-OPENFDA-ARTHROTEC-C001',
    document_title: 'ARTHROTEC',
    organization: 'U.S. Food and Drug Administration (OpenFDA)',
    document_type: 'drug_label',
    version: '38-20250814',
    effective_date: '2025-08-14',
    section_path: ['Boxed warning'],
    page_start: null,
    page_end: null,
    excerpt: 'ARTHROTEC 的生成路径原文摘录。',
    source_url: 'https://api.fda.gov/drug/label.json?search=id:%22arthrotec%22',
  }],
}

function mockFetch(searchResponse = searchPayload, generationResponse: unknown = generationPayload) {
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    if (input.endsWith('/api/health')) {
      return Promise.resolve(new Response(JSON.stringify({
        status: 'ok', service: 'api', request_id: 'test-request', database: 'connected',
      })))
    }
    if (input.endsWith('/api/answers/generate')) return Promise.resolve(new Response(JSON.stringify(generationResponse)))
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

async function generateFor(wrapper: ReturnType<typeof mount>, query: string) {
  await wrapper.findAll('.mode-button')[1].trigger('click')
  await wrapper.get('input[name="query"]').setValue(query)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

describe('App', () => {
  beforeEach(() => mockFetch())

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('reads and displays the backend health status', async () => {
    const wrapper = mount(App)
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/health')
    expect(wrapper.text()).toContain('服务已连接')
  })

  it('renders focused question guidance', async () => {
    const wrapper = mount(App)
    await flushPromises()

    expect(wrapper.text()).toContain('提问提示：单次核对仅基于有限证据切片')
  })

  it('renders a collapsed plain-text source excerpt that can be expanded', async () => {
    const wrapper = mount(App)
    await searchFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('已检索到依据')
    expect(wrapper.text()).toContain('38-20250814')
    expect(wrapper.text()).toContain('Boxed warning，页码未标注')
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({ method: 'POST' }))
    expect(fetch).not.toHaveBeenCalledWith('http://localhost:8000/api/answers/generate', expect.anything())
    expect(wrapper.text()).toContain('标签黑框警告指出')
    expect(wrapper.text()).toContain('核对结论')
    expect(wrapper.text()).toContain('原文摘录')
    expect(wrapper.text()).toContain('ARTHROTEC 的 boxed warning 原文。')
    expect(wrapper.get('.evidence-excerpt').classes()).not.toContain('expanded')
    expect(wrapper.get('.excerpt-toggle').text()).toBe('展开原文')

    await wrapper.get('.excerpt-toggle').trigger('click')

    expect(wrapper.get('.evidence-excerpt').classes()).toContain('expanded')
    expect(wrapper.get('.excerpt-toggle').text()).toBe('收起原文')
    expect(wrapper.text()).toContain('打开官方来源')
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

  it('does not request while deterministic inputs and filters change, then submits their current values once', async () => {
    const wrapper = mount(App)
    await flushPromises()
    vi.mocked(fetch).mockClear()

    await wrapper.get('input[name="query"]').setValue('PACLITAXEL dosage and administration')
    await wrapper.findAll('select')[0].setValue('drug_label')
    await wrapper.get('select[name="controlled-drug"]').setValue('paclitaxel')
    await flushPromises()

    expect(fetch).not.toHaveBeenCalled()

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"document_type":"drug_label"'),
    }))
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"version":"9-20230501"'),
    }))
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"effective_date":"2023-05-01"'),
    }))
    expect(wrapper.get('.result-query').text()).toBe('PACLITAXEL dosage and administration')

    vi.mocked(fetch).mockClear()
    await wrapper.get('input[name="query"]').setValue('PACLITAXEL warnings')
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
    expect(wrapper.get('.result-query').text()).toBe('PACLITAXEL dosage and administration')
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

  it('sends a separate generation request with the existing answer request payload', async () => {
    const wrapper = mount(App)
    await flushPromises()
    vi.mocked(fetch).mockClear()

    await generateFor(wrapper, 'ARTHROTEC boxed warning')

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers/generate', expect.objectContaining({
      method: 'POST',
      body: expect.stringContaining('"query":"ARTHROTEC boxed warning"'),
    }))
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers/generate', expect.objectContaining({
      body: expect.stringContaining('"strategy":"keyword"'),
    }))
    expect(wrapper.text()).toContain('AI 受控生成结果')
    expect(wrapper.text()).toContain('已生成受控结论')
    expect(wrapper.text()).toContain('ARTHROTEC 标签包含妊娠期禁用及严重风险提示。')
    expect(wrapper.text()).toContain('CIT-OPENFDA-ARTHROTEC-C001')
    expect(wrapper.text()).toContain('仅依据本次检索到的受控资料生成。')
    expect(wrapper.get('.generation-evidence-list').text()).toContain('已验证引用依据')
    expect(wrapper.get('.generation-evidence-list').text()).toContain('ARTHROTEC 的生成路径原文摘录。')
    expect(wrapper.get('.generation-evidence-list .evidence-excerpt').classes()).not.toContain('expanded')
    expect(wrapper.get('.generation-evidence-list .excerpt-toggle').text()).toBe('展开原文')
  })

  it('links each generation citation to its matching evidence card and clears the highlight', async () => {
    vi.useFakeTimers()
    const scrollIntoView = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoView,
    })
    mockFetch(searchPayload, {
      status: 'answered',
      claims: [
        { text: 'Second evidence.', citation_ids: ['CIT-SECOND'] },
        { text: 'First evidence.', citation_ids: ['CIT-FIRST'] },
      ],
      limitations: [],
      evidence: [
        {
          ...generationPayload.evidence[0],
          citation_id: 'CIT-SECOND',
          document_title: 'Second label',
          excerpt: 'Second selected excerpt.',
        },
        {
          ...generationPayload.evidence[0],
          citation_id: 'CIT-FIRST',
          document_title: 'First label',
          excerpt: 'First selected excerpt.',
        },
      ],
    })
    const wrapper = mount(App, { attachTo: document.body })

    await generateFor(wrapper, 'ARTHROTEC boxed warning')

    const citationLinks = wrapper.findAll('[aria-label="AI 受控生成结论"] .claim-citation')
    expect(citationLinks).toHaveLength(2)
    expect(citationLinks[0].attributes('href')).toBe('#generation-evidence-CIT-SECOND')
    expect(wrapper.get('#generation-evidence-CIT-SECOND').text()).toContain('Second selected excerpt.')
    expect(wrapper.get('#generation-evidence-CIT-FIRST').text()).toContain('First selected excerpt.')

    await citationLinks[0].trigger('click')

    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' })
    expect(wrapper.get('#generation-evidence-CIT-SECOND').classes()).toContain('highlighted')
    expect(wrapper.get('#generation-evidence-CIT-FIRST').classes()).not.toContain('highlighted')

    await wrapper.get('#generation-evidence-CIT-SECOND .excerpt-toggle').trigger('click')
    expect(wrapper.get('#generation-evidence-CIT-SECOND .evidence-excerpt').classes()).toContain('expanded')

    vi.advanceTimersByTime(1600)
    await wrapper.vm.$nextTick()
    expect(wrapper.get('#generation-evidence-CIT-SECOND').classes()).not.toContain('highlighted')
    wrapper.unmount()
  })

  it('does not request while generation inputs and filters change or replace the submitted query', async () => {
    const wrapper = mount(App)
    await flushPromises()
    vi.mocked(fetch).mockClear()

    await generateFor(wrapper, 'ARTHROTEC boxed warning')
    expect(wrapper.get('.result-query').text()).toBe('ARTHROTEC boxed warning')
    vi.mocked(fetch).mockClear()

    await wrapper.get('input[name="query"]').setValue('Bupropion contraindications')
    await wrapper.findAll('select')[0].setValue('drug_label')
    await wrapper.get('select[name="controlled-drug"]').setValue('bupropion')
    await flushPromises()

    expect(fetch).not.toHaveBeenCalled()
    expect(wrapper.get('.result-query').text()).toBe('ARTHROTEC boxed warning')

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers/generate', expect.objectContaining({
      body: expect.stringContaining('"query":"Bupropion contraindications"'),
    }))
    expect(wrapper.get('.result-query').text()).toBe('Bupropion contraindications')
  })

  it('fills a demo scenario without requesting until the form is submitted', async () => {
    const wrapper = mount(App)
    await flushPromises()
    vi.mocked(fetch).mockClear()

    await wrapper.findAll('.scenarios button')[1].trigger('click')
    await flushPromises()

    expect(wrapper.get<HTMLInputElement>('input[name="query"]').element.value).toBe('PACLITAXEL dosage and administration')
    expect(wrapper.get<HTMLSelectElement>('select[name="controlled-drug"]').element.value).toBe('paclitaxel')
    expect(wrapper.findAll<HTMLSelectElement>('select')[0].element.value).toBe('all')
    expect(fetch).not.toHaveBeenCalled()

    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/answers', expect.objectContaining({
      body: expect.stringContaining('"query":"PACLITAXEL dosage and administration"'),
    }))
    expect(wrapper.get('.result-query').text()).toBe('PACLITAXEL dosage and administration')
  })

  it('renders generation insufficient evidence without presenting it as an answer', async () => {
    mockFetch(searchPayload, {
      status: 'insufficient_evidence', claims: [], limitations: ['本次已授权证据不足。'], evidence: [],
    })
    const wrapper = mount(App)

    await generateFor(wrapper, '当前资料是否包含该问题？')

    expect(wrapper.text()).toContain('AI 受控生成结果')
    expect(wrapper.text()).toContain('证据不足')
    expect(wrapper.text()).toContain('本次已授权证据不足。')
    expect(wrapper.find('[aria-label="AI 受控生成结论"]').exists()).toBe(false)
    expect(wrapper.find('.generation-evidence-list').exists()).toBe(false)
  })

  it('maps generation_unavailable from a 503 detail code', async () => {
    vi.stubGlobal('fetch', vi.fn((input: string) => {
      if (input.endsWith('/api/health')) return Promise.resolve(new Response(JSON.stringify({ status: 'ok', database: 'connected' })))
      if (input.endsWith('/api/answers/generate')) {
        return Promise.resolve(new Response(JSON.stringify({
          detail: { code: 'generation_unavailable', message: 'Generation is unavailable.' },
        }), { status: 503 }))
      }
      if (input.endsWith('/api/answers')) return Promise.resolve(new Response(JSON.stringify(searchPayload)))
      return Promise.reject(new Error(`Unexpected request: ${input}`))
    }))
    const wrapper = mount(App)

    await generateFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('生成功能当前未开启')
    expect(wrapper.find('.generation-result').exists()).toBe(false)
    expect(wrapper.find('.status.insufficient_evidence').exists()).toBe(false)
  })

  it('uses a controlled degradation message for other generation 503 failures', async () => {
    vi.stubGlobal('fetch', vi.fn((input: string) => {
      if (input.endsWith('/api/health')) return Promise.resolve(new Response(JSON.stringify({ status: 'ok', database: 'connected' })))
      if (input.endsWith('/api/answers/generate')) {
        return Promise.resolve(new Response(JSON.stringify({
          detail: { code: 'generation_usage_incomplete', message: 'Generation could not produce a verified response.' },
        }), { status: 503 }))
      }
      if (input.endsWith('/api/answers')) return Promise.resolve(new Response(JSON.stringify(searchPayload)))
      return Promise.reject(new Error(`Unexpected request: ${input}`))
    }))
    const wrapper = mount(App)

    await generateFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('AI 受控生成功能暂不可用，本次未生成结果。')
    expect(wrapper.find('.generation-result').exists()).toBe(false)
    expect(wrapper.find('.status.insufficient_evidence').exists()).toBe(false)
  })

  it('renders a separate network failure message for generation', async () => {
    vi.stubGlobal('fetch', vi.fn((input: string) => {
      if (input.endsWith('/api/health')) return Promise.resolve(new Response(JSON.stringify({ status: 'ok', database: 'connected' })))
      if (input.endsWith('/api/answers/generate')) return Promise.reject(new TypeError('Failed to fetch'))
      if (input.endsWith('/api/answers')) return Promise.resolve(new Response(JSON.stringify(searchPayload)))
      return Promise.reject(new Error(`Unexpected request: ${input}`))
    }))
    const wrapper = mount(App)

    await generateFor(wrapper, 'ARTHROTEC boxed warning')

    expect(wrapper.text()).toContain('网络连接异常，AI 受控生成请求未完成。')
  })

  it('disables and ignores repeated generation submission while a request is pending', async () => {
    let resolveGeneration: ((response: Response) => void) | undefined
    vi.stubGlobal('fetch', vi.fn((input: string) => {
      if (input.endsWith('/api/health')) return Promise.resolve(new Response(JSON.stringify({ status: 'ok', database: 'connected' })))
      if (input.endsWith('/api/answers/generate')) {
        return new Promise<Response>((resolve) => {
          resolveGeneration = resolve
        })
      }
      if (input.endsWith('/api/answers')) return Promise.resolve(new Response(JSON.stringify(searchPayload)))
      return Promise.reject(new Error(`Unexpected request: ${input}`))
    }))
    const wrapper = mount(App)
    await flushPromises()
    vi.mocked(fetch).mockClear()
    await wrapper.findAll('.mode-button')[1].trigger('click')

    await wrapper.get('form').trigger('submit')
    await wrapper.get('form').trigger('submit')

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()

    resolveGeneration?.(new Response(JSON.stringify(generationPayload)))
    await flushPromises()
    expect(wrapper.text()).toContain('AI 受控生成结果')
  })
})
